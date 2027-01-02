/* homeclean local dashboard client */

const state = {
  overview: null,
  selectedProfileId: null,
  currentPlans: [],
  ruleOverrides: {},

  visualSources: [],
  visualRoots: [],
  visualCurrentPath: null,
  visualParentPath: null,
  visualBreadcrumbs: [],
  visualSubfolders: [],
  visualSubfoldersOpen: true,
  visualDestMode: "auto", // "auto" | "current" | "parent" | "other"
  visualDestRoot: null,
  visualItems: [],
  visualTotalCount: 0,
  visualHasMore: false,
  visualPageSize: 120,
  visualDestinations: [],
  visualPinned: [],
  visualTrash: null,
  visualSelected: new Set(),
  lastClickedIndex: null,
  hoveredItem: null,
  hoverTimer: null,
  visualMode: "grid", // "grid" | "speed"
  speedIndex: 0,
  lastVisualRunId: null,
  searchTimer: null,
  quickSliceOpen: false,
  quickSlicePreset: null,
  quickSlicePlan: null,
  quickSliceDisabledBuckets: new Set(),
  auditCustomPath: null,
  auditLastResults: [],
  lightboxItems: [],
  lightboxIndex: 0,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || `Request failed (${res.status})`);
  }
  return data;
}

function fmtBytes(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = Number(bytes);
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return i === 0 ? `${val} B` : `${val.toFixed(1)} ${units[i]}`;
}

function fmtDate(ts) {
  if (!ts) return "";
  const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function toast(message, { type = "info", undoRunId = null, undoCallback = null } = {}) {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.innerHTML = `<span>${esc(message)}</span>`;

  if (undoRunId || undoCallback) {
    const btn = document.createElement("button");
    btn.className = "btn btn-secondary btn-sm";
    btn.textContent = "Undo";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      if (undoCallback) {
        await undoCallback();
      } else if (undoRunId) {
        await performUndo(undoRunId);
      }
      el.remove();
    });
    el.appendChild(btn);
  }

  container.appendChild(el);
  setTimeout(() => el.remove(), undoRunId || undoCallback ? 8500 : 4500);
}

/* ---------------- INLINE DOUBLE-CLICK RENAME ---------------- */

function startInlineRename(targetEl, { getPath, getName, onRenamed }) {
  if (!targetEl || targetEl.dataset.editing === "1") return;
  const currentPath = getPath();
  const currentName = getName();
  if (!currentPath || !currentName) return;

  targetEl.dataset.editing = "1";
  const originalText = targetEl.textContent;

  const input = document.createElement("input");
  input.type = "text";
  input.className = "inline-rename-input";
  input.value = currentName;

  // Replace text content temporarily with the input
  targetEl.textContent = "";
  targetEl.appendChild(input);
  input.focus();

  // Select just the filename stem (before .ext) so typing preserves extension naturally
  const dotIdx = currentName.lastIndexOf(".");
  if (dotIdx > 0) {
    input.setSelectionRange(0, dotIdx);
  } else {
    input.select();
  }

  let finished = false;
  const cleanup = (displayText) => {
    if (finished) return;
    finished = true;
    delete targetEl.dataset.editing;
    targetEl.textContent = displayText;
  };

  const commit = async () => {
    if (finished) return;
    const raw = input.value.trim();
    if (!raw || raw === currentName) {
      cleanup(originalText);
      return;
    }
    input.disabled = true;
    try {
      const res = await api("/api/rename", {
        method: "POST",
        body: JSON.stringify({ path: currentPath, new_name: raw }),
      });
      if (res.unchanged) {
        cleanup(originalText);
        return;
      }
      cleanup(res.name);
      if (onRenamed) onRenamed(res);
      toast(`Renamed → ${res.name}`, {
        type: "success",
        undoRunId: res.run_id || null,
      });
    } catch (err) {
      cleanup(originalText);
      toast(err.message, { type: "error" });
    }
  };

  input.addEventListener("click", (e) => e.stopPropagation());
  input.addEventListener("dblclick", (e) => e.stopPropagation());
  input.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter") {
      e.preventDefault();
      commit();
    } else if (e.key === "Escape") {
      e.preventDefault();
      cleanup(originalText);
    }
  });
  input.addEventListener("blur", () => {
    commit();
  });
}

function syncRenamedItemInState(oldPath, newPath, newName) {
  const newExt = newName.includes(".") ? "." + newName.split(".").pop().toLowerCase() : "(none)";

  // Update visual grid/speed-sort items
  for (const it of state.visualItems) {
    if (it.path === oldPath) {
      it.path = newPath;
      it.name = newName;
      it.ext = newExt;
    }
  }
  if (state.visualSelected.has(oldPath)) {
    state.visualSelected.delete(oldPath);
    state.visualSelected.add(newPath);
  }
  if (state.hoveredItem && state.hoveredItem.path === oldPath) {
    state.hoveredItem.path = newPath;
    state.hoveredItem.name = newName;
  }

  // Update lightbox list items
  for (const lbItem of state.lightboxItems) {
    if (lbItem.path === oldPath) {
      lbItem.path = newPath;
      lbItem.name = newName;
    }
  }

  // Update any matching duplicate card in the Audit tab DOM
  $$(".dup-file-card").forEach((card) => {
    if (card.dataset.path === oldPath) {
      card.dataset.path = newPath;
      const nameEl = card.querySelector(".dup-file-name");
      if (nameEl) {
        nameEl.dataset.name = newName;
        nameEl.textContent = newName;
      }
      const img = card.querySelector(".audit-thumb-zoom");
      if (img) {
        img.dataset.path = newPath;
        img.dataset.name = newName;
      }
    }
  });

  // Update any matching grid card in Visual Sorter DOM
  $$(".thumb-card").forEach((card) => {
    if (card.dataset.path === oldPath) {
      card.dataset.path = newPath;
      const nameEl = card.querySelector(".thumb-name");
      if (nameEl) {
        nameEl.textContent = newName;
        nameEl.title = `${newName} (double-click to rename)`;
      }
    }
  });
}

/* ---------------- TABS ---------------- */

function switchTab(tabName) {
  $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tabName));
  $$(".panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tabName}`));

  if (tabName === "visual" && !state.visualCurrentPath) {
    const initialPath =
      state.visualSources[0]?.source_path ||
      state.overview?.profiles?.[0]?.path ||
      null;
    if (initialPath) {
      openVisualFolder(initialPath);
    }
  } else if (tabName === "audit") {
    loadIgnoredGroupsList();
  } else if (tabName === "history") {
    loadHistory();
  }
}

/* ---------------- OVERVIEW & AUTO-SORT ---------------- */

async function loadOverview() {
  const data = await api("/api/overview");
  state.overview = data;
  state.visualSources = data.visual_sources || [];
  renderProfileCards();
  populateSelects();

  if (state.selectedProfileId) {
    await loadPlan(state.selectedProfileId);
  }
}

function renderProfileCards() {
  const wrap = $("#profile-cards");
  const profiles = state.overview?.profiles || [];
  wrap.innerHTML = profiles
    .map((p) => {
      const sel = state.selectedProfileId === p.id ? "selected" : "";
      const dis = p.enabled ? "" : "disabled-card";
      const oddBadge = p.extensionless_count
        ? `<span class="pill pill-amber">${p.extensionless_count} no-ext</span>`
        : "";
      return `
        <div class="profile-card ${sel} ${dis}" data-profile="${esc(p.id)}">
          <div class="profile-top">
            <div>
              <div class="profile-name">${esc(p.name)}</div>
              <div class="profile-path">${esc(p.path)}</div>
            </div>
            <label class="checkbox-inline" title="Include in 'Preview All Enabled'">
              <input type="checkbox" class="profile-enable-toggle" data-id="${esc(p.id)}" ${p.enabled ? "checked" : ""} />
            </label>
          </div>
          <div class="profile-stats">
            <div><span class="stat-val">${p.loose_count}</span><span class="stat-lbl">Loose files</span></div>
            <div><span class="stat-val">${fmtBytes(p.total_bytes)}</span><span class="stat-lbl">Loose size</span></div>
            <div><span class="stat-val">${p.subdir_count}</span><span class="stat-lbl">Subfolders</span></div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            ${oddBadge}
            ${p.image_count ? `<span class="pill">${p.image_count} imgs</span>` : ""}
            ${p.video_count ? `<span class="pill">${p.video_count} vids</span>` : ""}
          </div>
          <div class="profile-footer">
            <span class="muted" style="font-size:12px;">${p.rules.filter((r) => r.enabled).length}/${p.rules.length} rules on</span>
            <div style="display:flex;gap:6px;">
              <button class="btn btn-ghost btn-sm btn-browse-profile" data-path="${esc(p.path)}">Browse</button>
              <button class="btn btn-secondary btn-sm btn-preview-profile" data-id="${esc(p.id)}">Preview Sort</button>
            </div>
          </div>
        </div>
      `;
    })
    .join("");

  wrap.querySelectorAll(".btn-preview-profile").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedProfileId = btn.dataset.id;
      state.ruleOverrides = {};
      renderProfileCards();
      loadPlan(btn.dataset.id);
    });
  });

  wrap.querySelectorAll(".btn-browse-profile").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchTab("visual");
      openVisualFolder(btn.dataset.path);
    });
  });

  wrap.querySelectorAll(".profile-enable-toggle").forEach((cb) => {
    cb.addEventListener("change", async () => {
      await api("/api/config/toggle", {
        method: "POST",
        body: JSON.stringify({ profile_id: cb.dataset.id, enabled: cb.checked }),
      });
      await loadOverview();
    });
  });
}

async function loadPlan(profileId) {
  const params = new URLSearchParams({ profile: profileId });
  if (Object.keys(state.ruleOverrides).length) {
    params.set("overrides", JSON.stringify(state.ruleOverrides));
  }
  const data = await api(`/api/plan?${params.toString()}`);
  state.currentPlans = data.plans || [];
  renderPlanWorkspace(profileId);
}

function renderPlanWorkspace(profileId) {
  const box = $("#plan-workspace");
  box.classList.remove("hidden");

  const allMoves = state.currentPlans.flatMap((pl) =>
    pl.moves.map((m) => ({ ...m, profile_id: pl.profile_id, profile_name: pl.profile_name }))
  );
  const allUnmatched = state.currentPlans.flatMap((pl) =>
    pl.unmatched.map((u) => ({ ...u, profile_name: pl.profile_name }))
  );
  const totalBytes = allMoves.reduce((acc, m) => acc + (m.size || 0), 0);

  if (profileId === "all") {
    $("#plan-title").textContent = "Dry-Run Preview — All Enabled Folders";
    $("#plan-subtitle").textContent = `${allMoves.length} planned move(s) (${fmtBytes(totalBytes)}) across ${state.currentPlans.length} folder(s). Nothing has moved yet.`;
    $("#plan-rules-bar").innerHTML = "";
  } else {
    const pl = state.currentPlans[0];
    const profileMeta = state.overview.profiles.find((p) => p.id === profileId);
    $("#plan-title").textContent = `Dry-Run Preview — ${pl?.profile_name || profileId}`;
    $("#plan-subtitle").textContent = `${pl.move_count} of ${pl.total_loose} loose file(s) matched (${fmtBytes(totalBytes)}). Toggle rules below to adjust before applying.`;
    renderRulesBar(profileMeta);
  }

  // Destination summary pills
  const destCounts = {};
  for (const m of allMoves) {
    const key = profileId === "all" ? `${m.profile_name}/${m.dest_folder}` : m.dest_folder;
    destCounts[key] = (destCounts[key] || 0) + 1;
  }
  const pillHtml = Object.entries(destCounts)
    .sort((a, b) => b[1] - a[1])
    .map(([dest, cnt]) => `<span class="pill pill-accent">→ ${esc(dest)}/ <strong>${cnt}</strong></span>`)
    .join("");
  $("#plan-summary-pills").innerHTML = pillHtml || `<span class="pill">No moves planned for current rules</span>`;

  // Table rows
  const tbody = $("#plan-tbody");
  if (!allMoves.length) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">No loose files match the enabled rules.</td></tr>`;
  } else {
    tbody.innerHTML = allMoves
      .map((m, idx) => {
        const note =
          m.status === "renamed_collision"
            ? `<span class="pill pill-amber">Renamed → ${esc(m.dest_name)}</span>`
            : m.status === "duplicate_at_dest"
            ? `<span class="pill pill-amber">Dup at dest → ${esc(m.dest_folder)}</span>`
            : m.dest_exists
            ? `<span class="pill pill-green">Existing folder</span>`
            : `<span class="pill">Will create folder</span>`;
        const destPrefix = profileId === "all" ? `${m.profile_name}/` : "";
        return `
          <tr>
            <td><input type="checkbox" class="move-row-cb" data-idx="${idx}" checked /></td>
            <td class="mono">${esc(m.name)}</td>
            <td class="mono">${esc(destPrefix + m.dest_folder)}/</td>
            <td>${esc(m.rule_name)}</td>
            <td>${fmtBytes(m.size)}</td>
            <td>${note}</td>
          </tr>
        `;
      })
      .join("");
  }

  $("#plan-select-all").checked = allMoves.length > 0;
  $("#btn-apply-plan").disabled = allMoves.length === 0;

  // Unmatched files collapsible
  const unBox = $("#plan-unmatched-box");
  if (allUnmatched.length) {
    unBox.classList.remove("hidden");
    $("#plan-unmatched-summary").textContent = `${allUnmatched.length} unmatched loose file(s) will stay untouched`;
    $("#plan-unmatched-list").innerHTML = allUnmatched
      .map((u) => `<span class="pill mono">${esc(u.name)} (${fmtBytes(u.size)})</span>`)
      .join("");
  } else {
    unBox.classList.add("hidden");
  }
}

function renderRulesBar(profileMeta) {
  const bar = $("#plan-rules-bar");
  if (!profileMeta) {
    bar.innerHTML = "";
    return;
  }
  bar.innerHTML = profileMeta.rules
    .map((r) => {
      const checked = r.id in state.ruleOverrides ? state.ruleOverrides[r.id] : r.enabled;
      return `
        <label class="rule-chip ${checked ? "on" : ""}">
          <input type="checkbox" class="rule-toggle-cb" data-profile="${esc(profileMeta.id)}" data-rule="${esc(r.id)}" ${checked ? "checked" : ""} />
          <span>${esc(r.name)}</span>
          <span class="muted">→ ${esc(r.destination)}</span>
        </label>
      `;
    })
    .join("");

  bar.querySelectorAll(".rule-toggle-cb").forEach((cb) => {
    cb.addEventListener("change", async () => {
      state.ruleOverrides[cb.dataset.rule] = cb.checked;
      await api("/api/config/toggle", {
        method: "POST",
        body: JSON.stringify({
          profile_id: cb.dataset.profile,
          rule_id: cb.dataset.rule,
          enabled: cb.checked,
        }),
      });
      await loadOverview();
    });
  });
}

async function applySelectedPlan() {
  const allMoves = state.currentPlans.flatMap((pl) => pl.moves);
  const selectedMoves = [];
  $$(".move-row-cb").forEach((cb) => {
    if (cb.checked) {
      const m = allMoves[Number(cb.dataset.idx)];
      if (m) selectedMoves.push({ source: m.source, destination: m.destination });
    }
  });

  if (!selectedMoves.length) {
    toast("No moves selected.", { type: "error" });
    return;
  }

  const label =
    state.selectedProfileId === "all"
      ? `Auto-Sort All (${selectedMoves.length} files)`
      : `Auto-Sort ${state.currentPlans[0]?.profile_name || state.selectedProfileId} (${selectedMoves.length} files)`;

  $("#btn-apply-plan").disabled = true;
  try {
    const receipt = await api("/api/apply", {
      method: "POST",
      body: JSON.stringify({
        moves: selectedMoves,
        label,
        profile_id: state.selectedProfileId || "",
      }),
    });
    toast(`Moved ${receipt.move_count} file(s).`, {
      type: "success",
      undoRunId: receipt.move_count > 0 ? receipt.run_id : null,
    });
    await loadOverview();
  } catch (err) {
    toast(err.message, { type: "error" });
  } finally {
    $("#btn-apply-plan").disabled = false;
  }
}

/* ---------------- VISUAL SORTER & FOLDER BROWSER ---------------- */

function populateSelects() {
  const visSel = $("#visual-source-select");
  visSel.innerHTML =
    `<option value="">— Shortcuts —</option>` +
    state.visualSources
      .map((s) => `<option value="${esc(s.source_path)}">${esc(s.name)} (${s.media_count})</option>`)
      .join("");
  if (state.visualCurrentPath && state.visualSources.some((s) => s.source_path === state.visualCurrentPath)) {
    visSel.value = state.visualCurrentPath;
  }

  populateAuditSelects();
}

function populateAuditSelects() {
  const profiles = state.overview?.profiles || [];
  const folderSel = $("#audit-folder-select");
  const compareSel = $("#audit-compare-select");
  const prevFolder = folderSel.value;
  const prevCompare = compareSel.value;

  const opts = [];
  if (state.auditCustomPath) {
    opts.push(`<option value="${esc(state.auditCustomPath)}">Current folder: ${esc(state.auditCustomPath)}</option>`);
  }
  opts.push(`<option value="__ALL__">All Configured Home Folders</option>`);
  for (const p of profiles) {
    opts.push(`<option value="${esc(p.path)}">${esc(p.name)} (${p.loose_count} loose · ${p.subdir_count} subdirs)</option>`);
  }
  for (const s of state.visualSources) {
    if (!profiles.some((p) => p.path === s.source_path)) {
      opts.push(`<option value="${esc(s.source_path)}">↳ ${esc(s.name)}</option>`);
    }
  }
  folderSel.innerHTML = opts.join("");
  if (state.auditCustomPath) {
    folderSel.value = state.auditCustomPath;
  } else if (prevFolder && Array.from(folderSel.options).some((o) => o.value === prevFolder)) {
    folderSel.value = prevFolder;
  } else if (profiles.length) {
    const pics = profiles.find((p) => p.id === "pictures") || profiles[0];
    folderSel.value = pics.path;
  }

  const cmpOpts = [`<option value="">None — scan within selected folder</option>`];
  for (const p of profiles) {
    cmpOpts.push(`<option value="${esc(p.path)}">${esc(p.name)} (all subfolders)</option>`);
  }
  for (const s of state.visualSources) {
    if (!profiles.some((p) => p.path === s.source_path)) {
      cmpOpts.push(`<option value="${esc(s.source_path)}">↳ ${esc(s.name)}</option>`);
    }
  }
  compareSel.innerHTML = cmpOpts.join("");
  if (prevCompare && Array.from(compareSel.options).some((o) => o.value === prevCompare)) {
    compareSel.value = prevCompare;
  }

  refreshAuditSubfolders();
}

async function refreshAuditSubfolders() {
  const folderPath = $("#audit-folder-select").value;
  const subSel = $("#audit-subfolder-select");
  const prevSub = subSel.value;
  if (!folderPath || folderPath === "__ALL__") {
    subSel.classList.add("hidden");
    subSel.innerHTML = "";
    return;
  }
  try {
    const data = await api(`/api/browse?path=${encodeURIComponent(folderPath)}&sub_sort=count`);
    const subs = data.subfolders || [];
    if (!subs.length) {
      subSel.classList.add("hidden");
      subSel.innerHTML = "";
      return;
    }
    subSel.classList.remove("hidden");
    subSel.innerHTML =
      `<option value="">All / Loose in folder</option>` +
      subs.map((d) => `<option value="${esc(d.path)}">↳ ${esc(d.name)} (${d.file_count})</option>`).join("");
    if (prevSub && Array.from(subSel.options).some((o) => o.value === prevSub)) {
      subSel.value = prevSub;
    }
  } catch (_) {
    subSel.classList.add("hidden");
  }
}

function openVisualFolder(folderPath, { preserveDest = false } = {}) {
  state.visualCurrentPath = folderPath;
  if (!preserveDest) {
    state.visualDestMode = "auto";
    state.visualDestRoot = null;
  }
  state.speedIndex = 0;
  state.visualSelected.clear();
  state.lastClickedIndex = null;
  $("#subfolder-filter").value = "";
  const p = loadVisualFolder({ append: false });
  if (state.quickSliceOpen && state.quickSlicePreset) {
    p.then(() => loadQuickSlicePlan(state.quickSlicePreset));
  }
  return p;
}

async function loadVisualFolder({ append = false } = {}) {
  if (!state.visualCurrentPath) return;

  const offset = append ? state.visualItems.length : 0;
  const params = new URLSearchParams({
    path: state.visualCurrentPath,
    include_all: $("#visual-include-all").checked ? "1" : "0",
    sort: $("#visual-sort").value || "name",
    sub_sort: $("#subfolder-sort").value || "count",
    search: $("#visual-search").value.trim(),
    offset: String(offset),
    limit: String(state.visualPageSize),
  });

  if (state.visualDestMode !== "auto" && state.visualDestRoot) {
    params.set("dest_root", state.visualDestRoot);
  }

  const data = await api(`/api/visual/list?${params.toString()}`);
  const src = data.source || {};

  state.visualCurrentPath = src.source_path || state.visualCurrentPath;
  state.visualParentPath = src.parent_path || null;
  state.visualBreadcrumbs = src.breadcrumbs || [];
  state.visualRoots = data.roots || [];
  state.visualSubfolders = data.subfolders || [];
  state.visualDestinations = data.destinations || [];
  state.visualPinned = src.pinned_folders || [];
  state.visualTrash = data.trash || null;
  state.visualDestRoot = src.destination_root || state.visualCurrentPath;
  state.visualTotalCount = data.total_count ?? (data.items || []).length;
  state.visualHasMore = Boolean(data.has_more);

  // Sync visualDestMode to whatever backend resolved when in "auto"
  if (state.visualDestMode === "auto") {
    if (state.visualDestRoot === state.visualCurrentPath) {
      state.visualDestMode = "current";
    } else if (state.visualParentPath && state.visualDestRoot === state.visualParentPath) {
      state.visualDestMode = "parent";
    } else {
      state.visualDestMode = "other";
    }
  }

  if (append) {
    state.visualItems = state.visualItems.concat(data.items || []);
  } else {
    state.visualItems = data.items || [];
    state.visualSelected.clear();
    state.lastClickedIndex = null;
    state.speedIndex = Math.min(state.speedIndex, Math.max(0, state.visualItems.length - 1));
  }

  // Sync quick-jump dropdown if current path matches a shortcut
  const visSel = $("#visual-source-select");
  visSel.value = state.visualSources.some((s) => s.source_path === state.visualCurrentPath)
    ? state.visualCurrentPath
    : "";

  renderFolderBrowser();
  renderTrashBox();
  renderDestModeControls();
  renderVisualDestinations();
  renderVisualContent();
}

function renderTrashBox() {
  const t = state.visualTrash;
  const box = $("#trash-box");
  if (!t) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  $("#trash-count-pill").textContent = String(t.count ?? 0);
  const moveBtn = $("#btn-move-trash");
  moveBtn.disabled = Boolean(t.is_current);
  moveBtn.querySelector("span:last-child").textContent = t.is_current
    ? `Viewing ${t.name}`
    : `Move to ${t.name}`;
  $("#btn-open-trash").disabled = !t.exists;
}

function renderFolderBrowser() {
  // Top root pills
  const activeRootPath = state.visualBreadcrumbs[0]?.path || "";
  $("#visual-root-pills").innerHTML = state.visualRoots
    .map((r) => {
      const active = r.path === activeRootPath ? "active" : "";
      return `<button class="root-pill ${active}" data-path="${esc(r.path)}">${esc(r.name)}</button>`;
    })
    .join("");

  $$("#visual-root-pills .root-pill").forEach((btn) => {
    btn.addEventListener("click", () => openVisualFolder(btn.dataset.path));
  });

  // Up button & breadcrumbs
  const upBtn = $("#btn-folder-up");
  upBtn.disabled = !state.visualParentPath;

  $("#visual-breadcrumbs").innerHTML = state.visualBreadcrumbs
    .map((c, idx) => {
      const isLast = idx === state.visualBreadcrumbs.length - 1;
      const sep = idx > 0 ? `<span class="crumb-sep">›</span>` : "";
      return `${sep}<button class="crumb-btn ${isLast ? "current" : ""}" data-path="${esc(c.path)}">${esc(c.name)}</button>`;
    })
    .join("");

  $$("#visual-breadcrumbs .crumb-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.path !== state.visualCurrentPath) {
        openVisualFolder(btn.dataset.path);
      }
    });
  });

  // Subfolder strip
  const box = $("#subfolder-browser");
  if (!state.visualSubfolders.length) {
    box.classList.add("hidden");
    return;
  }

  box.classList.remove("hidden");
  renderSubfolderStrip();
}

function renderSubfolderStrip() {
  const q = $("#subfolder-filter").value.trim().toLowerCase();
  const subs = q
    ? state.visualSubfolders.filter((d) => d.name.toLowerCase().includes(q))
    : state.visualSubfolders;

  $("#subfolder-toggle-label").textContent = `${state.visualSubfoldersOpen ? "▾" : "▸"} Subfolders (${state.visualSubfolders.length})`;
  const strip = $("#subfolder-strip");
  strip.classList.toggle("hidden", !state.visualSubfoldersOpen);

  if (!state.visualSubfoldersOpen) return;

  if (!subs.length) {
    strip.innerHTML = `<div class="muted" style="font-size:12px;padding:4px;">No matching subfolders.</div>`;
    return;
  }

  strip.innerHTML = subs
    .map((d) => {
      const subText = d.subdir_count ? ` · ${d.subdir_count} dir${d.subdir_count === 1 ? "" : "s"}` : "";
      const sizeText = d.total_bytes ? ` · ${fmtBytes(d.total_bytes)}` : "";
      return `
        <button class="subfolder-chip" data-path="${esc(d.path)}" title="Open ${esc(d.name)}">
          <span class="subfolder-chip-name">${esc(d.name)}</span>
          <span class="subfolder-chip-meta">${d.file_count} file${d.file_count === 1 ? "" : "s"}${subText}${sizeText}</span>
        </button>
      `;
    })
    .join("");

  strip.querySelectorAll(".subfolder-chip").forEach((btn) => {
    btn.addEventListener("click", () => openVisualFolder(btn.dataset.path));
  });
}

function renderDestModeControls() {
  $("#btn-dest-current").classList.toggle("active", state.visualDestMode === "current");
  $("#btn-dest-parent").classList.toggle("active", state.visualDestMode === "parent");
  $("#btn-dest-other").classList.toggle("active", state.visualDestMode === "other");
  $("#btn-dest-parent").disabled = !state.visualParentPath;

  const otherSel = $("#dest-other-root");
  otherSel.innerHTML = state.visualRoots
    .map((r) => `<option value="${esc(r.path)}">${esc(r.name)} (${esc(r.path)})</option>`)
    .join("");
  if (state.visualDestMode === "other") {
    otherSel.classList.remove("hidden");
    if (state.visualRoots.some((r) => r.path === state.visualDestRoot)) {
      otherSel.value = state.visualDestRoot;
    }
  } else {
    otherSel.classList.add("hidden");
  }

  $("#dest-root-label").textContent = state.visualDestRoot || "";
}

function renderVisualContent() {
  const items = state.visualItems;
  const searchActive = Boolean($("#visual-search").value.trim());
  const countText =
    state.visualTotalCount > items.length
      ? `Showing ${items.length} of ${state.visualTotalCount} items`
      : `${state.visualTotalCount} item${state.visualTotalCount === 1 ? "" : "s"}`;
  $("#visual-count-label").textContent = countText;
  $("#btn-select-all-visual").textContent = searchActive
    ? `Select Filtered (${items.length})`
    : `Select Loaded (${items.length})`;
  updateSelectionBadge();

  const loadMoreWrap = $("#visual-load-more-wrap");
  if (state.visualMode === "grid" && state.visualHasMore) {
    loadMoreWrap.classList.remove("hidden");
    const remaining = state.visualTotalCount - items.length;
    $("#btn-load-more").textContent = `Load More (${remaining} remaining)`;
  } else {
    loadMoreWrap.classList.add("hidden");
  }

  if (state.visualMode === "grid") {
    $("#visual-grid-view").classList.remove("hidden");
    $("#visual-speed-view").classList.add("hidden");
    renderVisualGrid(items);
  } else {
    $("#visual-grid-view").classList.add("hidden");
    $("#visual-speed-view").classList.remove("hidden");
    renderSpeedSort(items);
  }
}

function updateSelectionBadge() {
  const n = state.visualSelected.size;
  const badge = $("#visual-selected-label");
  if (n > 0) {
    badge.classList.remove("hidden");
    badge.textContent = `${n} selected`;
  } else {
    badge.classList.add("hidden");
  }
}

function renderVisualGrid(items) {
  hideHoverPreview();
  const grid = $("#visual-grid");
  if (!items.length) {
    grid.innerHTML = `<div class="empty-state card" style="grid-column:1/-1;">No loose media files left in this folder!</div>`;
    return;
  }

  grid.innerHTML = items
    .map((item, idx) => {
      const sel = state.visualSelected.has(item.path) ? "selected" : "";
      const dims = item.dimensions ? `${item.dimensions[0]}×${item.dimensions[1]}` : item.ext;
      const thumbUrl = `/api/thumb?path=${encodeURIComponent(item.path)}&size=260`;
      const isVisual = item.kind === "image" || item.kind === "video";
      const mediaHtml = isVisual
        ? `<img src="${thumbUrl}" loading="lazy" decoding="async" alt="${esc(item.name)}" onerror="this.style.display='none'" />`
        : `<span class="mono muted">${esc(item.ext)}</span>`;
      const badge = item.kind === "video" ? `<span class="thumb-badge">VIDEO</span>` : "";

      return `
        <div class="thumb-card ${sel}" data-idx="${idx}" data-path="${esc(item.path)}">
          <div class="thumb-media">
            ${mediaHtml}
            ${badge}
            <div class="thumb-check">✓</div>
          </div>
          <div class="thumb-meta">
            <div class="thumb-name renameable" title="${esc(item.name)} (double-click to rename)">${esc(item.name)}</div>
            <div class="thumb-sub">${esc(dims)} · ${fmtBytes(item.size)}</div>
          </div>
        </div>
      `;
    })
    .join("");

  grid.querySelectorAll(".thumb-card").forEach((card) => {
    const idx = Number(card.dataset.idx);
    const item = items[idx];

    card.addEventListener("click", (e) => {
      hideHoverPreview();
      const path = card.dataset.path;
      if (e.shiftKey && state.lastClickedIndex !== null) {
        const start = Math.min(state.lastClickedIndex, idx);
        const end = Math.max(state.lastClickedIndex, idx);
        for (let i = start; i <= end; i++) {
          if (items[i]) state.visualSelected.add(items[i].path);
        }
      } else {
        if (state.visualSelected.has(path)) {
          state.visualSelected.delete(path);
        } else {
          state.visualSelected.add(path);
        }
      }
      state.lastClickedIndex = idx;
      // Fast toggle class without rebuilding entire grid DOM
      grid.querySelectorAll(".thumb-card").forEach((el) => {
        el.classList.toggle("selected", state.visualSelected.has(el.dataset.path));
      });
      updateSelectionBadge();
    });

    card.addEventListener("dblclick", () => {
      hideHoverPreview();
      if (item) openLightbox(item, items, idx);
    });

    const nameEl = card.querySelector(".thumb-name");
    if (nameEl && item) {
      nameEl.addEventListener("click", (e) => {
        if (nameEl.dataset.editing === "1") e.stopPropagation();
      });
      nameEl.addEventListener("dblclick", (e) => {
        e.stopPropagation();
        hideHoverPreview();
        startInlineRename(nameEl, {
          getPath: () => item.path,
          getName: () => item.name,
          onRenamed: (res) => syncRenamedItemInState(res.old_path, res.path, res.name),
        });
      });
    }

    card.addEventListener("mouseenter", () => {
      state.hoveredItem = item;
      if (!$("#visual-hover-preview")?.checked) return;
      if (!item || (item.kind !== "image" && item.kind !== "video")) return;
      clearTimeout(state.hoverTimer);
      state.hoverTimer = setTimeout(() => showHoverPreview(item, card), 500);
    });

    card.addEventListener("mouseleave", () => {
      if (state.hoveredItem === item) state.hoveredItem = null;
      hideHoverPreview();
    });
  });
}

function showHoverPreview(item, anchorEl) {
  const pop = $("#hover-preview");
  const media = $("#hover-preview-media");
  const dims = item.dimensions ? `${item.dimensions[0]}×${item.dimensions[1]} · ` : "";
  $("#hover-preview-name").textContent = item.name;
  $("#hover-preview-sub").textContent = `${dims}${fmtBytes(item.size)} · ${fmtDate(item.mtime)}`;

  const previewUrl =
    item.ext === ".svg"
      ? `/api/media?path=${encodeURIComponent(item.path)}`
      : `/api/thumb?path=${encodeURIComponent(item.path)}&size=640`;
  media.innerHTML = `<img src="${previewUrl}" alt="${esc(item.name)}" />`;

  pop.classList.remove("hidden");

  // Position smartly beside the hovered card without clipping the viewport
  const rect = anchorEl.getBoundingClientRect();
  const popW = Math.min(440, window.innerWidth - 24);
  const popH = 420;
  const gap = 14;

  let left = rect.right + gap;
  if (left + popW > window.innerWidth - 12) {
    left = rect.left - popW - gap;
  }
  if (left < 12) {
    left = Math.max(12, Math.min(window.innerWidth - popW - 12, rect.left));
  }

  let top = rect.top - 24;
  if (top + popH > window.innerHeight - 12) {
    top = window.innerHeight - popH - 12;
  }
  if (top < 12) top = 12;

  pop.style.left = `${Math.round(left)}px`;
  pop.style.top = `${Math.round(top)}px`;
}

function hideHoverPreview() {
  clearTimeout(state.hoverTimer);
  $("#hover-preview")?.classList.add("hidden");
}

function openLightbox(item, list = null, index = 0) {
  state.lightboxItems = Array.isArray(list) && list.length ? list : [item];
  state.lightboxIndex = Math.max(0, Math.min(index, state.lightboxItems.length - 1));
  renderLightboxCurrent();
  $("#lightbox").classList.remove("hidden");
}

function renderLightboxCurrent() {
  const item = state.lightboxItems[state.lightboxIndex];
  if (!item) return;

  const total = state.lightboxItems.length;
  const counterEl = $("#lightbox-counter");
  const prevBtn = $("#btn-lightbox-prev");
  const nextBtn = $("#btn-lightbox-next");
  if (total > 1) {
    counterEl.textContent = `${state.lightboxIndex + 1} / ${total}`;
    counterEl.classList.remove("hidden");
    prevBtn.classList.remove("hidden");
    nextBtn.classList.remove("hidden");
  } else {
    counterEl.classList.add("hidden");
    prevBtn.classList.add("hidden");
    nextBtn.classList.add("hidden");
  }

  // If this lightbox item is tied to a duplicate card, show live Keep/Move toggle right in the Lightbox
  const dupToggle = $("#lightbox-dup-toggle");
  if (item.dupCard) {
    const markedMove = item.dupCard.dataset.move === "1";
    dupToggle.className = markedMove ? "pill pill-amber dup-toggle-btn" : "pill pill-green dup-toggle-btn";
    dupToggle.textContent = markedMove ? "Move → _Duplicates" : "Keep";
    dupToggle.classList.remove("hidden");
  } else {
    dupToggle.classList.add("hidden");
  }

  const dims = item.dimensions ? `${item.dimensions[0]}×${item.dimensions[1]} · ` : "";
  const lbTitle = $("#lightbox-title");
  lbTitle.textContent = item.name;
  lbTitle.classList.add("renameable");
  lbTitle.title = "Double-click to rename";
  $("#lightbox-meta").textContent = `${dims}${fmtBytes(item.size)} · ${fmtDate(item.mtime)}`;

  const mediaUrl = `/api/media?path=${encodeURIComponent(item.path)}`;
  const wrap = $("#lightbox-media");
  if (item.kind === "video") {
    wrap.innerHTML = `<video src="${mediaUrl}" controls autoplay></video>`;
  } else if (item.kind === "image") {
    wrap.innerHTML = `<img src="${mediaUrl}" alt="${esc(item.name)}" />`;
  } else {
    wrap.innerHTML = `<div class="empty-state mono">${esc(item.name)} (${fmtBytes(item.size)})</div>`;
  }
}

function stepLightbox(delta) {
  const total = state.lightboxItems.length;
  if (total <= 1) return;
  state.lightboxIndex = (state.lightboxIndex + delta + total) % total;
  renderLightboxCurrent();
}

function closeLightbox() {
  const lb = $("#lightbox");
  if (lb.classList.contains("hidden")) return;
  lb.classList.add("hidden");
  $("#lightbox-media").innerHTML = "";
  state.lightboxItems = [];
  state.lightboxIndex = 0;
}

function renderSpeedSort(items) {
  const wrap = $("#speed-media-wrap");
  if (!items.length) {
    $("#speed-counter").textContent = "0 / 0";
    $("#speed-filename").textContent = "All caught up!";
    $("#speed-meta").textContent = "";
    wrap.innerHTML = `<div class="empty-state">No loose files left to sort in this folder.</div>`;
    return;
  }

  if (state.speedIndex >= items.length) state.speedIndex = 0;
  if (state.speedIndex < 0) state.speedIndex = items.length - 1;

  const item = items[state.speedIndex];
  const dims = item.dimensions ? `${item.dimensions[0]}×${item.dimensions[1]} · ` : "";
  $("#speed-counter").textContent = `${state.speedIndex + 1} / ${state.visualTotalCount}`;
  const speedName = $("#speed-filename");
  speedName.textContent = item.name;
  speedName.classList.add("renameable");
  speedName.title = "Double-click to rename";
  $("#speed-meta").textContent = `${dims}${fmtBytes(item.size)} · ${fmtDate(item.mtime)}`;

  // Pre-fetch next batch in Speed-Sort when nearing end of loaded items
  if (state.visualHasMore && state.speedIndex >= items.length - 5) {
    loadVisualFolder({ append: true });
  }

  const mediaUrl = `/api/media?path=${encodeURIComponent(item.path)}`;
  if (item.kind === "video") {
    wrap.innerHTML = `<video src="${mediaUrl}" controls preload="metadata"></video>`;
  } else if (item.kind === "image") {
    wrap.innerHTML = `<img src="${mediaUrl}" alt="${esc(item.name)}" />`;
  } else {
    wrap.innerHTML = `<div class="empty-state mono">${esc(item.name)} (${fmtBytes(item.size)})</div>`;
  }
}

function getPinnedDestinationObjects() {
  const byName = new Map(state.visualDestinations.map((d) => [d.name.toLowerCase(), d]));
  const pinned = [];
  for (const name of state.visualPinned) {
    const found = byName.get(name.toLowerCase());
    if (found) pinned.push(found);
  }
  if (!pinned.length) {
    return state.visualDestinations.slice(0, 9);
  }
  return pinned.slice(0, 9);
}

function renderVisualDestinations() {
  const q = $("#dest-search").value.trim().toLowerCase();
  const pinnedObjs = getPinnedDestinationObjects();
  const pinnedSection = $("#dest-pinned-section");

  if (pinnedObjs.length && !q) {
    pinnedSection.classList.remove("hidden");
    $("#dest-pinned-list").innerHTML = pinnedObjs
      .map(
        (d, idx) => `
        <button class="dest-btn" data-path="${esc(d.path)}" data-name="${esc(d.name)}">
          <span class="dest-left">
            <span class="dest-key">${idx + 1}</span>
            <span class="dest-name">${esc(d.name)}</span>
          </span>
          <span class="dest-count">${d.item_count}</span>
        </button>
      `
      )
      .join("");
  } else {
    pinnedSection.classList.add("hidden");
  }

  const filtered = q
    ? state.visualDestinations.filter((d) => d.name.toLowerCase().includes(q))
    : state.visualDestinations;

  $("#dest-all-list").innerHTML = filtered.length
    ? filtered
        .map(
          (d) => `
        <button class="dest-btn" data-path="${esc(d.path)}" data-name="${esc(d.name)}">
          <span class="dest-left">
            <span class="dest-name">${esc(d.name)}</span>
          </span>
          <span class="dest-count">${d.item_count}</span>
        </button>
      `
        )
        .join("")
    : `<div class="muted" style="font-size:12px;padding:6px;">No matching folders.</div>`;

  $$(".dest-btn").forEach((btn) => {
    btn.addEventListener("click", () => moveVisualToFolder(btn.dataset.path, btn.dataset.name));
  });
}

async function moveVisualToFolder(destPath, destName, { isTrash = false } = {}) {
  hideHoverPreview();
  const items = state.visualItems;
  let filesToMove = [];

  if (state.visualMode === "speed") {
    const cur = items[state.speedIndex];
    if (!cur) return;
    filesToMove = [cur.path];
  } else {
    filesToMove = Array.from(state.visualSelected);
    if (!filesToMove.length) {
      toast("Select one or more thumbnails first.", { type: "error" });
      return;
    }
  }

  try {
    const receipt = await api("/api/visual/move", {
      method: "POST",
      body: JSON.stringify({ files: filesToMove, destination_dir: destPath }),
    });
    state.lastVisualRunId = receipt.run_id;
    toast(`Moved ${receipt.move_count} file(s) → ${destName}`, {
      type: "success",
      undoRunId: receipt.run_id,
    });

    // Instant optimistic UI update (no blocking full-folder rescan!)
    const movedSet = new Set(filesToMove);
    state.visualItems = state.visualItems.filter((it) => !movedSet.has(it.path));
    state.visualTotalCount = Math.max(0, state.visualTotalCount - receipt.move_count);
    filesToMove.forEach((p) => state.visualSelected.delete(p));
    state.lastClickedIndex = null;
    if (state.speedIndex >= state.visualItems.length) {
      state.speedIndex = Math.max(0, state.visualItems.length - 1);
    }

    if (isTrash && state.visualTrash) {
      state.visualTrash.count = (state.visualTrash.count || 0) + receipt.move_count;
      state.visualTrash.exists = true;
      renderTrashBox();
    } else {
      const destObj = state.visualDestinations.find((d) => d.path === destPath);
      if (destObj) {
        destObj.item_count = (destObj.item_count || 0) + receipt.move_count;
        renderVisualDestinations();
      }
    }

    renderVisualContent();

    // If current page was emptied while more pages exist, fetch next batch
    if (!state.visualItems.length && state.visualHasMore) {
      loadVisualFolder({ append: false });
    }
  } catch (err) {
    toast(err.message, { type: "error" });
  }
}

function moveSelectedToTrash() {
  if (!state.visualTrash || state.visualTrash.is_current) return;
  moveVisualToFolder(state.visualTrash.path, state.visualTrash.name, { isTrash: true });
}

/* ---------------- QUICK-SLICE FOLDER PRESETS ---------------- */

function toggleQuickSlicePanel(forceOpen = null) {
  state.quickSliceOpen = forceOpen !== null ? forceOpen : !state.quickSliceOpen;
  $("#quickslice-panel").classList.toggle("hidden", !state.quickSliceOpen);
  $("#btn-toggle-quickslice").classList.toggle("btn-primary", state.quickSliceOpen);
  $("#btn-toggle-quickslice").classList.toggle("btn-secondary", !state.quickSliceOpen);

  if (state.quickSliceOpen && state.visualCurrentPath) {
    const folderName = state.visualBreadcrumbs[state.visualBreadcrumbs.length - 1]?.name || "Folder";
    $("#quickslice-title").textContent = `Quick-Slice: ${folderName}`;
    loadQuickSlicePlan(state.quickSlicePreset || "by_image_smart");
  }
}

async function loadQuickSlicePlan(preset) {
  if (!state.visualCurrentPath) return;
  state.quickSlicePreset = preset;
  state.quickSliceDisabledBuckets.clear();

  $$(".qs-preset-btn").forEach((b) => b.classList.toggle("active", b.dataset.preset === preset));
  const folderName = state.visualBreadcrumbs[state.visualBreadcrumbs.length - 1]?.name || "Folder";
  $("#quickslice-title").textContent = `Quick-Slice: ${folderName}`;

  try {
    const q = new URLSearchParams({ path: state.visualCurrentPath, preset });
    const plan = await api(`/api/quick-slice/plan?${q.toString()}`);
    state.quickSlicePlan = plan;
    renderQuickSlicePlan();
  } catch (err) {
    toast(err.message, { type: "error" });
  }
}

function getActiveQuickSliceMoves() {
  const moves = state.quickSlicePlan?.moves || [];
  return moves.filter((m) => !state.quickSliceDisabledBuckets.has(m.dest_folder));
}

function renderQuickSlicePlan() {
  const plan = state.quickSlicePlan;
  const body = $("#quickslice-body");
  if (!plan) {
    body.classList.add("hidden");
    return;
  }
  body.classList.remove("hidden");

  const entries = Object.entries(plan.by_destination || {}).sort((a, b) => b[1] - a[1]);
  const bucketsEl = $("#quickslice-buckets");
  if (!entries.length) {
    bucketsEl.innerHTML = `<span class="pill">No loose files in this folder matched this preset.</span>`;
  } else {
    bucketsEl.innerHTML = entries
      .map(([dest, count]) => {
        const isOff = state.quickSliceDisabledBuckets.has(dest);
        return `
          <button class="bucket-toggle-pill ${isOff ? "off" : ""}" data-bucket="${esc(dest)}" title="Click to toggle this bucket">
            <span>${isOff ? "✕" : "✓"}</span>
            <span>→ ${esc(dest)}/</span>
            <strong>${count}</strong>
          </button>
        `;
      })
      .join("");

    bucketsEl.querySelectorAll(".bucket-toggle-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        const b = btn.dataset.bucket;
        if (state.quickSliceDisabledBuckets.has(b)) {
          state.quickSliceDisabledBuckets.delete(b);
        } else {
          state.quickSliceDisabledBuckets.add(b);
        }
        renderQuickSlicePlan();
      });
    });
  }

  const activeMoves = getActiveQuickSliceMoves();
  const applyBtn = $("#btn-apply-quickslice");
  applyBtn.disabled = activeMoves.length === 0;
  applyBtn.textContent = `Apply Slice Moves (${activeMoves.length})`;

  const totalBytes = activeMoves.reduce((acc, m) => acc + (m.size || 0), 0);
  $("#quickslice-details-summary").textContent = `Preview ${activeMoves.length} move(s) (${fmtBytes(totalBytes)})`;
  $("#quickslice-tbody").innerHTML = activeMoves.length
    ? activeMoves
        .slice(0, 300)
        .map(
          (m) => `
          <tr>
            <td class="mono">${esc(m.name)}</td>
            <td class="mono">${esc(m.dest_folder)}/</td>
            <td>${esc(m.rule_name)}</td>
            <td>${fmtBytes(m.size)}</td>
          </tr>
        `
        )
        .join("")
    : `<tr><td colspan="4" class="empty-state">All buckets deselected or no matching files.</td></tr>`;
}

async function applyQuickSlice() {
  const activeMoves = getActiveQuickSliceMoves();
  if (!activeMoves.length) return;
  const folderName = state.quickSlicePlan?.folder_name || "Folder";
  const preset = state.quickSlicePreset || "slice";

  const btn = $("#btn-apply-quickslice");
  btn.disabled = true;
  try {
    const receipt = await api("/api/apply", {
      method: "POST",
      body: JSON.stringify({
        moves: activeMoves.map((m) => ({ source: m.source, destination: m.destination })),
        label: `Quick-Slice (${preset}) in ${folderName} (${activeMoves.length} files)`,
      }),
    });
    toast(`Quick-sliced ${receipt.move_count} file(s) inside ${folderName}.`, {
      type: "success",
      undoRunId: receipt.move_count > 0 ? receipt.run_id : null,
    });
    await loadVisualFolder({ append: false });
    await loadOverview();
    if (state.quickSliceOpen && state.quickSlicePreset) {
      await loadQuickSlicePlan(state.quickSlicePreset);
    }
  } catch (err) {
    toast(err.message, { type: "error" });
  } finally {
    btn.disabled = false;
  }
}

async function createNewVisualFolder() {
  const input = $("#new-folder-input");
  const name = input.value.trim();
  const parentDir = state.visualDestRoot || $("#dest-root-label").textContent.trim();
  if (!name || !parentDir) return;

  try {
    const res = await api("/api/visual/mkdir", {
      method: "POST",
      body: JSON.stringify({ parent_dir: parentDir, name }),
    });
    input.value = "";
    toast(`Created folder "${res.name}"`, { type: "success" });
    await loadVisualFolder({ append: false });
  } catch (err) {
    toast(err.message, { type: "error" });
  }
}

/* ---------------- AUDIT (EXACT, VISUAL NEAR-DUPLICATES & ODDBALLS) ---------------- */

function openAuditForFolder(folderPath, { autoScan = true } = {}) {
  state.auditCustomPath = folderPath;
  switchTab("audit");
  populateAuditSelects();
  if (autoScan) runAudit();
}

async function runAudit() {
  const baseVal = $("#audit-folder-select").value || "__ALL__";
  const subVal = $("#audit-subfolder-select").value || "";
  const targetPath = subVal || baseVal;
  const comparePath = $("#audit-compare-select").value || "";
  const recursive = $("#audit-recursive").checked ? "1" : "0";
  const near = $("#audit-near-enabled").checked ? "1" : "0";
  const threshold = $("#audit-threshold-select").value || "6";

  const box = $("#audit-results");
  box.innerHTML = `<div class="empty-state card">Scanning files${near === "1" ? " &amp; computing visual image hashes" : ""}...</div>`;

  const params = new URLSearchParams({
    recursive,
    near,
    threshold,
    compare_recursive: "1",
  });
  if (targetPath === "__ALL__") {
    params.set("profile", "all");
  } else {
    params.set("path", targetPath);
    if (comparePath && comparePath !== targetPath) {
      params.set("compare_path", comparePath);
    }
  }

  try {
    const data = await api(`/api/audit?${params.toString()}`);
    const audits = data.audits || [];
    state.auditLastResults = audits;
    if (typeof data.total_ignored_rules === "number") {
      $("#btn-toggle-ignores").textContent = `Ignored Groups (${data.total_ignored_rules})`;
    }
    const html = audits.map((a, aIdx) => renderAuditSection(a, aIdx)).join("");
    box.innerHTML = html || `<div class="empty-state card">Nothing to report.</div>`;
    wireAuditActions();
  } catch (err) {
    box.innerHTML = `<div class="empty-state card">${esc(err.message)}</div>`;
  }
}

async function loadIgnoredGroupsList() {
  try {
    const data = await api("/api/audit/ignores");
    const ignores = data.ignores || [];
    $("#btn-toggle-ignores").textContent = `Ignored Groups (${ignores.length})`;
    const listEl = $("#audit-ignores-list");
    if (!ignores.length) {
      listEl.innerHTML = `<p class="muted" style="margin:0;font-size:12px;">No dismissed groups yet. Click <strong>Not Duplicates</strong> on any group to permanently hide it from future scans.</p>`;
      return;
    }
    listEl.innerHTML = ignores
      .map(
        (ig) => `
        <div class="oddball-row" style="margin-top:6px;">
          <div style="min-width:0;">
            <span class="mono" style="font-weight:550;">${esc(ig.label)}</span>
            <span class="pill" style="margin-left:8px;">${ig.count || ig.paths.length} files</span>
            <span class="muted" style="margin-left:8px;font-size:11px;">${fmtDate(ig.created_at)}</span>
          </div>
          <button type="button" class="btn btn-ghost btn-sm btn-restore-ignore" data-id="${esc(ig.id)}">Restore</button>
        </div>
      `
      )
      .join("");

    listEl.querySelectorAll(".btn-restore-ignore").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          await api("/api/audit/unignore", {
            method: "POST",
            body: JSON.stringify({ id: btn.dataset.id }),
          });
          toast("Restored group — click Scan Now to see it again.", { type: "success" });
          await loadIgnoredGroupsList();
        } catch (err) {
          toast(err.message, { type: "error" });
          btn.disabled = false;
        }
      });
    });
  } catch (_) {}
}

function renderDuplicateGroupCard(group, rootPath, groupKey, isNear) {
  const badgeHtml = isNear
    ? `<span class="pill pill-accent">${group.similarity_pct}% visual match</span>`
    : `<span class="pill pill-amber">Exact copy · ${fmtBytes(group.size)} each</span>`;

  const initialMoveCount = group.files.filter((f) => !f.keep_suggested).length;

  return `
    <div class="dup-group" data-group-key="${esc(groupKey)}" data-kind="${isNear ? "near" : "exact"}" data-root="${esc(rootPath)}">
      <div class="dup-group-head">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="dup-collapse-btn" title="Collapse or expand this group" aria-expanded="true">
            <span class="dup-chevron">▾</span>
            <strong class="dup-group-count">${group.files.length} files</strong>
          </button>
          ${badgeHtml}
          <span class="muted">(${fmtBytes(group.wasted_bytes)} extra)</span>
        </div>
        <div class="dup-group-actions">
          <button type="button" class="btn btn-ghost btn-sm btn-group-ignore" title="Mark these remaining files as Not Duplicates so they won't appear in future scans">Not Duplicates</button>
          <button type="button" class="btn btn-ghost btn-sm btn-group-keep-all" title="Mark all files in this group as Keep">Keep All</button>
          <button type="button" class="btn btn-ghost btn-sm btn-group-mark-all" title="Mark all files in this group to move to _Duplicates">Mark All</button>
          <button type="button" class="btn btn-secondary btn-sm btn-quarantine-group" ${initialMoveCount === 0 ? "disabled" : ""}>
            Move ${initialMoveCount} marked → _Duplicates
          </button>
        </div>
      </div>
      <div class="dup-files">
        ${group.files
          .map((f) => {
            const markedMove = !f.keep_suggested;
            const thumb = f.is_image
              ? `<img class="audit-thumb-zoom" src="/api/thumb?path=${encodeURIComponent(f.path)}&size=200" data-path="${esc(f.path)}" data-name="${esc(f.name)}" data-size="${f.size}" data-mtime="${f.mtime}" data-dims="${f.dimensions ? esc(f.dimensions.join("×")) : ""}" loading="lazy" alt="" title="Click to preview full size" />`
              : "";
            const dims = f.dimensions ? `<span class="pill">${f.dimensions[0]}×${f.dimensions[1]}</span>` : "";
            const sideBadge =
              f.side === "compare"
                ? `<span class="pill pill-accent">In compare folder</span>`
                : "";
            const toggleClass = markedMove ? "pill pill-amber dup-toggle-btn" : "pill pill-green dup-toggle-btn";
            const toggleLabel = markedMove ? "Move → _Duplicates" : "Keep";
            const relRaw = f.rel_path || f.name;
            const slashIdx = relRaw.lastIndexOf("/");
            const dirPrefix = slashIdx >= 0 ? relRaw.slice(0, slashIdx + 1) : "";
            const baseName = slashIdx >= 0 ? relRaw.slice(slashIdx + 1) : relRaw;
            return `
              <div class="dup-file-card ${markedMove ? "marked-move" : ""}" data-path="${esc(f.path)}" data-move="${markedMove ? "1" : "0"}">
                ${thumb}
                <div style="min-width:0;flex:1;">
                  <div class="mono" style="word-break:break-all;font-weight:550;">
                    ${dirPrefix ? `<span class="muted">${esc(dirPrefix)}</span>` : ""}<span class="dup-file-name renameable" data-name="${esc(baseName)}" title="Double-click to rename">${esc(baseName)}</span>
                  </div>
                  <div class="muted" style="font-size:11px;margin:3px 0 5px;">${fmtBytes(f.size)} · ${fmtDate(f.mtime)}</div>
                  <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;">
                    <button type="button" class="${toggleClass}" title="Click to toggle Keep vs Move">${toggleLabel}</button>
                    ${dims}
                    ${sideBadge}
                  </div>
                </div>
              </div>
            `;
          })
          .join("")}
      </div>
    </div>
  `;
}

function renderAuditSection(audit, aIdx) {
  const exactGroups = audit.duplicate_groups || [];
  const nearGroups = audit.near_duplicate_groups || [];
  const oddballs = audit.oddballs || [];
  const cacheThumbs = audit.cache_thumbnails || [];
  const dupRoot = audit.duplicates_root || audit.root;
  const dupLabel = audit.duplicates_label || "_Duplicates";
  const trashLabel = audit.trash_label || "_TrashReview";

  const exactMarkedCount = exactGroups.reduce(
    (sum, g) => sum + g.files.filter((f) => !f.keep_suggested).length,
    0
  );
  const nearMarkedCount = nearGroups.reduce(
    (sum, g) => sum + g.files.filter((f) => !f.keep_suggested).length,
    0
  );

  const scopeNote = audit.compare_root
    ? `${audit.loose_count} file(s) vs ${audit.compare_count} in ${audit.compare_root}`
    : `${audit.loose_count} file(s) scanned${audit.recursive ? " (recursive)" : " (loose only)"}`;
  const ignoredNote = audit.ignored_hidden ? ` · ${audit.ignored_hidden} ignored` : "";

  const cacheHtml = cacheThumbs.length
    ? `
      <div class="dup-group" style="border-color:rgba(239,100,97,0.35);">
        <div class="dup-group-head" style="margin-bottom:8px;">
          <div>
            <strong>${cacheThumbs.length} verified GNOME/FreeDesktop cache thumbnail(s)</strong>
            <span class="muted"> · ${fmtBytes(audit.cache_thumbnails_bytes || 0)} total · tagged with <code>Thumb::URI</code> inside PNG metadata (originals untouched)</span>
          </div>
          <button type="button" class="btn btn-danger-ghost btn-sm btn-trash-cache-thumbs"
            data-section="${aIdx}"
            data-root="${esc(dupRoot)}"
            data-trash-label="${esc(trashLabel)}">
            Move All (${cacheThumbs.length}) → ${esc(trashLabel)}
          </button>
        </div>
        <details>
          <summary class="muted" style="cursor:pointer;font-size:12px;">Preview sample metadata (${Math.min(25, cacheThumbs.length)} of ${cacheThumbs.length})</summary>
          <div style="margin-top:8px;max-height:200px;overflow-y:auto;display:flex;flex-direction:column;gap:4px;">
            ${cacheThumbs
              .slice(0, 25)
              .map(
                (c) => `
                <div class="mono" style="font-size:11px;color:var(--muted);">
                  <strong style="color:var(--text);">${esc(c.rel_path || c.name)}</strong>
                  (${c.dimensions[0]}×${c.dimensions[1]}, ${fmtBytes(c.size)}) ← ${esc(c.source_uri)}
                </div>
              `
              )
              .join("")}
          </div>
        </details>
      </div>
    `
    : "";

  const dupsHtml = exactGroups.length
    ? exactGroups.map((g, gIdx) => renderDuplicateGroupCard(g, dupRoot, `ex-${aIdx}-${gIdx}`, false)).join("")
    : `<p class="muted" style="margin:6px 0 0;">No exact duplicates found.</p>`;

  const nearHtml = !audit.near_enabled
    ? `<p class="muted" style="margin:6px 0 0;">Visual near-duplicate scan was turned off.</p>`
    : nearGroups.length
    ? nearGroups.map((g, gIdx) => renderDuplicateGroupCard(g, dupRoot, `nr-${aIdx}-${gIdx}`, true)).join("")
    : `<p class="muted" style="margin:6px 0 0;">No visual near-duplicates found at current sensitivity.</p>`;

  const oddHtml = oddballs.length
    ? oddballs
        .map((o) => {
          const btn = o.suggested_ext
            ? `<button type="button" class="btn btn-secondary btn-sm btn-add-ext" data-path="${esc(o.path)}" data-ext="${esc(o.suggested_ext)}">Rename → ${esc(o.name + o.suggested_ext)}</button>`
            : `<span class="muted" style="font-size:12px;">No automatic extension</span>`;
          return `
            <div class="oddball-row">
              <div>
                <span class="mono" style="font-weight:600;">${esc(o.rel_path || o.name)}</span>
                <span class="pill pill-accent" style="margin-left:8px;">${esc(o.label)}</span>
                <span class="muted" style="margin-left:8px;">${fmtBytes(o.size)}</span>
              </div>
              <div>${btn}</div>
            </div>
          `;
        })
        .join("")
    : `<p class="muted" style="margin:6px 0 0;">No extensionless files found.</p>`;

  return `
    <div class="card audit-section-card" data-section="${aIdx}" data-filter="all" data-dup-root="${esc(dupRoot)}" data-dup-label="${esc(dupLabel)}">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <div>
          <h2 style="margin:0;">${esc(audit.profile_name)}</h2>
          <div class="muted" style="font-size:12px;">${esc(audit.root)} · ${esc(scopeNote + ignoredNote)} · Target: <code>${esc(dupLabel)}</code></div>
        </div>
        <div class="audit-filter-bar">
          <button type="button" class="pill audit-filter-pill active-filter" data-filter="all" title="Show all categories">All</button>
          ${cacheThumbs.length ? `<button type="button" class="pill pill-red audit-filter-pill audit-badge-cache" data-filter="cache" title="Click to show only verified system cache thumbnails">${cacheThumbs.length} cache</button>` : ""}
          <button type="button" class="pill audit-filter-pill audit-badge-exact ${exactGroups.length ? "pill-amber" : "pill-green"}" data-filter="exact" title="Click to show only 100% exact duplicates">${exactGroups.length} exact</button>
          <button type="button" class="pill audit-filter-pill audit-badge-near ${nearGroups.length ? "pill-accent" : ""}" data-filter="near" title="Click to show only visual near-duplicates">${nearGroups.length} visual near</button>
          <button type="button" class="pill audit-filter-pill audit-badge-odd" data-filter="odd" title="Click to show only extensionless files">${oddballs.length} no-ext</button>
        </div>
      </div>

      ${
        cacheThumbs.length
          ? `<div class="audit-subsection" data-subkind="cache" style="margin-top:16px;">
              <div class="dest-group-title">System Cache Thumbnails (GNOME / FreeDesktop)</div>
              ${cacheHtml}
            </div>`
          : ""
      }

      <div class="audit-subsection" data-subkind="exact" style="margin-top:16px;">
        <div class="audit-subhead">
          <div class="dest-group-title">Exact Duplicates (100% Byte-Identical)</div>
          <div class="dup-group-actions">
            ${exactGroups.length > 1 ? `<button type="button" class="btn btn-ghost btn-sm btn-toggle-collapse-all" data-kind="exact" data-collapsed="0">Collapse All</button>` : ""}
            <button type="button" class="btn btn-primary btn-sm btn-quarantine-kind" data-kind="exact" data-root="${esc(dupRoot)}" ${exactMarkedCount === 0 ? "disabled" : ""}>
              Move All Exact (${exactMarkedCount}) → ${esc(dupLabel)}
            </button>
          </div>
        </div>
        ${dupsHtml}
      </div>

      <div class="audit-subsection" data-subkind="near" style="margin-top:18px;">
        <div class="audit-subhead">
          <div>
            <div class="dest-group-title">Visual Near-Duplicates (Resized / Re-Encoded Images)</div>
            <p class="muted" style="font-size:12px;margin:3px 0 0;">Review case-by-case: click any <strong>Keep</strong> / <strong>Move</strong> badge to flip which copy stays, or click a thumbnail to zoom in.</p>
          </div>
          <div class="dup-group-actions">
            ${nearGroups.length > 1 ? `<button type="button" class="btn btn-ghost btn-sm btn-toggle-collapse-all" data-kind="near" data-collapsed="0">Collapse All</button>` : ""}
            <button type="button" class="btn btn-secondary btn-sm btn-quarantine-kind" data-kind="near" data-root="${esc(dupRoot)}" ${nearMarkedCount === 0 ? "disabled" : ""}>
              Move Marked Near (${nearMarkedCount}) → ${esc(dupLabel)}
            </button>
          </div>
        </div>
        ${nearHtml}
      </div>

      <div class="audit-subsection" data-subkind="odd" style="margin-top:18px;">
        <div class="dest-group-title">Extensionless / Mystery Files</div>
        ${oddHtml}
      </div>
    </div>
  `;
}

function updateAuditSectionCounters(section) {
  const dupLabel = section.dataset.dupLabel || "_Duplicates";
  const exactLeft = section.querySelectorAll('.dup-group[data-kind="exact"]').length;
  const nearLeft = section.querySelectorAll('.dup-group[data-kind="near"]').length;
  const exactBadge = section.querySelector(".audit-badge-exact");
  const nearBadge = section.querySelector(".audit-badge-near");
  if (exactBadge) {
    exactBadge.textContent = `${exactLeft} exact`;
    exactBadge.classList.toggle("pill-amber", exactLeft > 0);
    exactBadge.classList.toggle("pill-green", exactLeft === 0);
  }
  if (nearBadge) {
    nearBadge.textContent = `${nearLeft} visual near`;
    nearBadge.classList.toggle("pill-accent", nearLeft > 0);
  }

  const exactMarked = section.querySelectorAll('.dup-group[data-kind="exact"] .dup-file-card[data-move="1"]').length;
  const nearMarked = section.querySelectorAll('.dup-group[data-kind="near"] .dup-file-card[data-move="1"]').length;
  const exactBtn = section.querySelector('.btn-quarantine-kind[data-kind="exact"]');
  const nearBtn = section.querySelector('.btn-quarantine-kind[data-kind="near"]');
  if (exactBtn) {
    exactBtn.disabled = exactMarked === 0;
    exactBtn.textContent = `Move All Exact (${exactMarked}) → ${dupLabel}`;
  }
  if (nearBtn) {
    nearBtn.disabled = nearMarked === 0;
    nearBtn.textContent = `Move Marked Near (${nearMarked}) → ${dupLabel}`;
  }
}

function applyAuditFilter(section, filterKind) {
  section.dataset.filter = filterKind;
  section.querySelectorAll(".audit-filter-pill").forEach((pill) => {
    const isActive = pill.dataset.filter === filterKind;
    pill.classList.toggle("active-filter", isActive);
    pill.classList.toggle("dimmed", filterKind !== "all" && !isActive);
  });
  section.querySelectorAll(".audit-subsection").forEach((sub) => {
    const show = filterKind === "all" || sub.dataset.subkind === filterKind;
    sub.classList.toggle("hidden", !show);
  });
}

function pruneMovedAuditFiles(section, movedPaths) {
  const movedSet = new Set(movedPaths);
  section.querySelectorAll(".dup-file-card").forEach((card) => {
    if (movedSet.has(card.dataset.path)) {
      card.remove();
    }
  });

  // Remove any group that now has fewer than 2 remaining files, update counts on others
  section.querySelectorAll(".dup-group").forEach((grp) => {
    const cards = grp.querySelectorAll(".dup-file-card");
    if (cards.length < 2) {
      grp.remove();
      return;
    }
    const countEl = grp.querySelector(".dup-group-count");
    if (countEl) countEl.textContent = `${cards.length} files`;
    const marked = grp.querySelectorAll('.dup-file-card[data-move="1"]').length;
    const grpBtn = grp.querySelector(".btn-quarantine-group");
    if (grpBtn) {
      grpBtn.disabled = marked === 0;
      grpBtn.textContent = `Move ${marked} marked → _Duplicates`;
    }
  });

  updateAuditSectionCounters(section);
}

function setDupCardMoveState(card, move) {
  card.dataset.move = move ? "1" : "0";
  card.classList.toggle("marked-move", move);
  const btn = card.querySelector(".dup-toggle-btn");
  if (btn) {
    btn.className = move ? "pill pill-amber dup-toggle-btn" : "pill pill-green dup-toggle-btn";
    btn.textContent = move ? "Move → _Duplicates" : "Keep";
  }
}

function updateDupGroupButton(group) {
  const grpMarked = group.querySelectorAll('.dup-file-card[data-move="1"]').length;
  const grpBtn = group.querySelector(".btn-quarantine-group");
  if (grpBtn) {
    grpBtn.disabled = grpMarked === 0;
    grpBtn.textContent = `Move ${grpMarked} marked → _Duplicates`;
  }
}

function wireAuditActions() {
  // Clickable filter pills (All / Exact / Visual Near / No-Ext)
  $$(".audit-filter-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      const section = pill.closest(".audit-section-card");
      const clicked = pill.dataset.filter;
      const current = section.dataset.filter || "all";
      const next = clicked === current && clicked !== "all" ? "all" : clicked;
      applyAuditFilter(section, next);
    });
  });

  // One-click move for verified GNOME/FreeDesktop cache thumbnails -> _TrashReview
  $$(".btn-trash-cache-thumbs").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const secIdx = Number(btn.dataset.section);
      const audit = state.auditLastResults[secIdx];
      const files = (audit?.cache_thumbnails || []).map((c) => c.path);
      if (!files.length) return;
      const root = btn.dataset.root;
      const trashLabel = btn.dataset.trashLabel || "_TrashReview";
      const section = btn.closest(".audit-section-card");
      btn.disabled = true;
      btn.textContent = `Moving ${files.length}...`;
      try {
        const receipt = await api("/api/audit/trash-cache-thumbs", {
          method: "POST",
          body: JSON.stringify({ root, files }),
        });
        toast(`Moved ${receipt.move_count} cache thumbnail(s) → ${trashLabel}.`, {
          type: "success",
          undoRunId: receipt.run_id,
        });
        section?.querySelector('.audit-subsection[data-subkind="cache"]')?.remove();
        section?.querySelector(".audit-badge-cache")?.remove();
        if (section && section.dataset.filter === "cache") {
          applyAuditFilter(section, "all");
        }
        loadOverview();
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
        btn.textContent = `Move All (${files.length}) → ${trashLabel}`;
      }
    });
  });

  // Double-click any filename in Duplicates to rename it inline
  $$(".dup-file-name").forEach((nameEl) => {
    nameEl.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      const card = nameEl.closest(".dup-file-card");
      startInlineRename(nameEl, {
        getPath: () => card.dataset.path,
        getName: () => nameEl.dataset.name || nameEl.textContent.trim(),
        onRenamed: (res) => {
          nameEl.dataset.name = res.name;
          syncRenamedItemInState(res.old_path, res.path, res.name);
        },
      });
    });
  });

  // Click any thumbnail in Audit to open full-size Lightbox with left/right arrows across that group
  $$(".audit-thumb-zoom").forEach((img) => {
    img.addEventListener("click", () => {
      const group = img.closest(".dup-group");
      const groupThumbs = group ? Array.from(group.querySelectorAll(".audit-thumb-zoom")) : [img];
      const list = groupThumbs.map((el) => ({
        path: el.dataset.path,
        name: el.dataset.name,
        kind: "image",
        size: Number(el.dataset.size || 0),
        mtime: Number(el.dataset.mtime || 0),
        dimensions: el.dataset.dims ? el.dataset.dims.split("×").map(Number) : null,
        dupCard: el.closest(".dup-file-card"),
      }));
      const idx = Math.max(0, groupThumbs.indexOf(img));
      openLightbox(list[idx], list, idx);
    });
  });

  // Collapse / expand individual duplicate groups
  $$(".dup-collapse-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const group = btn.closest(".dup-group");
      const collapsed = group.classList.toggle("collapsed");
      const chev = btn.querySelector(".dup-chevron");
      if (chev) chev.textContent = collapsed ? "▸" : "▾";
      btn.setAttribute("aria-expanded", collapsed ? "false" : "true");
    });
  });

  // Collapse All / Expand All per subsection
  $$(".btn-toggle-collapse-all").forEach((btn) => {
    btn.addEventListener("click", () => {
      const section = btn.closest(".audit-section-card");
      const kind = btn.dataset.kind;
      const shouldCollapse = btn.dataset.collapsed !== "1";
      btn.dataset.collapsed = shouldCollapse ? "1" : "0";
      btn.textContent = shouldCollapse ? "Expand All" : "Collapse All";
      section.querySelectorAll(`.dup-group[data-kind="${kind}"]`).forEach((grp) => {
        grp.classList.toggle("collapsed", shouldCollapse);
        const toggle = grp.querySelector(".dup-collapse-btn");
        const chev = grp.querySelector(".dup-chevron");
        if (chev) chev.textContent = shouldCollapse ? "▸" : "▾";
        if (toggle) toggle.setAttribute("aria-expanded", shouldCollapse ? "false" : "true");
      });
    });
  });

  // Dismiss group permanently as "Not Duplicates" (won't appear in future scans)
  $$(".btn-group-ignore").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const group = btn.closest(".dup-group");
      const section = btn.closest(".audit-section-card");
      const files = Array.from(group.querySelectorAll(".dup-file-card")).map((c) => c.dataset.path);
      if (files.length < 2) return;
      btn.disabled = true;
      try {
        const res = await api("/api/audit/ignore", {
          method: "POST",
          body: JSON.stringify({ files }),
        });
        const ign = res.ignore;
        group.remove();
        updateAuditSectionCounters(section);
        loadIgnoredGroupsList();
        toast(`Dismissed ${files.length} files as Not Duplicates — won't show up again.`, {
          type: "success",
          undoCallback: async () => {
            await api("/api/audit/unignore", {
              method: "POST",
              body: JSON.stringify({ id: ign.id }),
            });
            toast("Restored dismissed group.", { type: "success" });
            await loadIgnoredGroupsList();
            if ($("#tab-audit").classList.contains("active")) {
              await runAudit();
            }
          },
        });
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
      }
    });
  });

  // Per-group "Keep All" and "Mark All" convenience buttons
  $$(".btn-group-keep-all").forEach((btn) => {
    btn.addEventListener("click", () => {
      const group = btn.closest(".dup-group");
      const section = btn.closest(".audit-section-card");
      group.querySelectorAll(".dup-file-card").forEach((c) => setDupCardMoveState(c, false));
      updateDupGroupButton(group);
      updateAuditSectionCounters(section);
    });
  });

  $$(".btn-group-mark-all").forEach((btn) => {
    btn.addEventListener("click", () => {
      const group = btn.closest(".dup-group");
      const section = btn.closest(".audit-section-card");
      group.querySelectorAll(".dup-file-card").forEach((c) => setDupCardMoveState(c, true));
      updateDupGroupButton(group);
      updateAuditSectionCounters(section);
    });
  });

  // Toggle Keep vs Move on individual duplicate cards
  $$(".dup-toggle-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const card = btn.closest(".dup-file-card");
      const group = btn.closest(".dup-group");
      const section = btn.closest(".audit-section-card");
      const nowMove = card.dataset.move !== "1";
      setDupCardMoveState(card, nowMove);
      updateDupGroupButton(group);
      updateAuditSectionCounters(section);
    });
  });

  // Per-group move button — updates DOM cleanly in place (no disruptive full rescan!)
  $$(".btn-quarantine-group").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const group = btn.closest(".dup-group");
      const section = btn.closest(".audit-section-card");
      const root = group.dataset.root;
      const dupLabel = section.dataset.dupLabel || "_Duplicates";
      const files = Array.from(group.querySelectorAll('.dup-file-card[data-move="1"]')).map((c) => c.dataset.path);
      if (!files.length) return;
      btn.disabled = true;
      try {
        const receipt = await api("/api/audit/quarantine-duplicates", {
          method: "POST",
          body: JSON.stringify({ root, files }),
        });
        toast(`Moved ${receipt.move_count} duplicate(s) → ${dupLabel}.`, {
          type: "success",
          undoRunId: receipt.run_id,
        });
        pruneMovedAuditFiles(section, files);
        loadOverview();
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
      }
    });
  });

  // Separate bulk move buttons for Exact Duplicates vs Visual Near-Duplicates
  $$(".btn-quarantine-kind").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const section = btn.closest(".audit-section-card");
      const kind = btn.dataset.kind;
      const root = btn.dataset.root;
      const dupLabel = section.dataset.dupLabel || "_Duplicates";
      const files = Array.from(new Set(
        Array.from(section.querySelectorAll(`.dup-group[data-kind="${kind}"] .dup-file-card[data-move="1"]`)).map((c) => c.dataset.path)
      ));
      if (!files.length) return;
      btn.disabled = true;
      try {
        const receipt = await api("/api/audit/quarantine-duplicates", {
          method: "POST",
          body: JSON.stringify({ root, files }),
        });
        toast(`Moved ${receipt.move_count} ${kind === "exact" ? "exact" : "visual near"} duplicate(s) → ${dupLabel}.`, {
          type: "success",
          undoRunId: receipt.run_id,
        });
        pruneMovedAuditFiles(section, files);
        loadOverview();
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
      }
    });
  });

  $$(".btn-add-ext").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const row = btn.closest(".oddball-row");
      const section = btn.closest(".audit-section-card");
      btn.disabled = true;
      try {
        const receipt = await api("/api/audit/rename-ext", {
          method: "POST",
          body: JSON.stringify({ path: btn.dataset.path, ext: btn.dataset.ext }),
        });
        toast(`Renamed file (added ${btn.dataset.ext}).`, {
          type: "success",
          undoRunId: receipt.run_id,
        });
        if (row) row.remove();
        const oddLeft = section ? section.querySelectorAll(".oddball-row").length : 0;
        const oddBadge = section?.querySelector(".audit-badge-odd");
        if (oddBadge) oddBadge.textContent = `${oddLeft} no-ext`;
        loadOverview();
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
      }
    });
  });
}

/* ---------------- HISTORY & UNDO ---------------- */

async function loadHistory() {
  const data = await api("/api/history");
  const runs = data.runs || [];
  const box = $("#history-list");

  if (!runs.length) {
    box.innerHTML = `<div class="empty-state card">No moves recorded yet. Once you apply a sort, you can undo any batch here.</div>`;
    return;
  }

  box.innerHTML = runs
    .map((r) => {
      const statusBadge = r.undone
        ? `<span class="pill">Undone</span>`
        : `<span class="pill pill-green">Active</span>`;
      const undoBtn = r.undone
        ? ""
        : `<button class="btn btn-secondary btn-sm btn-undo-run" data-run="${esc(r.run_id)}">Undo Run</button>`;
      const movesPreview = (r.moves || [])
        .slice(0, 40)
        .map((m) => `<div class="mono" style="font-size:12px;padding:3px 0;">${esc(m.name)} → ${esc(m.destination)}</div>`)
        .join("");

      return `
        <div class="card history-card">
          <div class="history-head">
            <div>
              <strong>${esc(r.label)}</strong>
              <div class="muted" style="font-size:12px;">${fmtDate(r.timestamp)} · Run ${esc(r.run_id)}</div>
            </div>
            <div style="display:flex;align-items:center;gap:10px;">
              ${statusBadge}
              ${undoBtn}
            </div>
          </div>
          <details>
            <summary class="muted" style="cursor:pointer;font-size:12px;">View ${r.move_count} move(s)</summary>
            <div style="margin-top:8px;max-height:220px;overflow-y:auto;">${movesPreview}</div>
          </details>
        </div>
      `;
    })
    .join("");

  $$(".btn-undo-run").forEach((btn) => {
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await performUndo(btn.dataset.run);
      await loadHistory();
    });
  });
}

async function performUndo(runId) {
  try {
    const res = await api("/api/undo", {
      method: "POST",
      body: JSON.stringify({ run_id: runId }),
    });
    toast(`Restored ${res.restored} file(s).`, { type: "success" });
    await loadOverview();
    if ($("#tab-visual").classList.contains("active")) {
      await loadVisualFolder({ append: false });
    } else if ($("#tab-audit").classList.contains("active")) {
      await runAudit();
    }
  } catch (err) {
    toast(err.message, { type: "error" });
  }
}

/* ---------------- EVENTS & KEYBOARD SHORTCUTS ---------------- */

function initEvents() {
  $$(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));

  $("#btn-refresh").addEventListener("click", async () => {
    await loadOverview();
    if ($("#tab-visual").classList.contains("active")) await loadVisualFolder({ append: false });
    toast("Refreshed folder scan.");
  });

  $("#btn-quit").addEventListener("click", async () => {
    try {
      await api("/api/shutdown", { method: "POST", body: "{}" });
    } catch (_) {}
    document.body.innerHTML = `
      <div style="display:grid;place-items:center;height:100vh;text-align:center;color:#92a0b8;">
        <div>
          <h2 style="color:#e6ebf5;margin-bottom:6px;">homeclean stopped</h2>
          <p>You can close this tab. Run <code style="color:#5b8cff;">homeclean</code> anytime to launch it again.</p>
        </div>
      </div>`;
  });

  $("#btn-preview-all").addEventListener("click", () => {
    state.selectedProfileId = "all";
    state.ruleOverrides = {};
    renderProfileCards();
    loadPlan("all");
  });

  $("#plan-select-all").addEventListener("change", (e) => {
    $$(".move-row-cb").forEach((cb) => (cb.checked = e.target.checked));
  });

  $("#btn-apply-plan").addEventListener("click", applySelectedPlan);

  // Visual sorter & folder browser events
  $("#visual-source-select").addEventListener("change", (e) => {
    if (e.target.value) openVisualFolder(e.target.value);
  });

  $("#btn-folder-up").addEventListener("click", () => {
    if (state.visualParentPath) openVisualFolder(state.visualParentPath);
  });

  $("#btn-toggle-subfolders").addEventListener("click", () => {
    state.visualSubfoldersOpen = !state.visualSubfoldersOpen;
    renderSubfolderStrip();
  });

  $("#subfolder-filter").addEventListener("input", renderSubfolderStrip);
  $("#subfolder-sort").addEventListener("change", () => loadVisualFolder({ append: false }));

  $("#visual-include-all").addEventListener("change", () => loadVisualFolder({ append: false }));
  $("#visual-sort").addEventListener("change", () => {
    state.speedIndex = 0;
    loadVisualFolder({ append: false });
  });
  $("#visual-search").addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.speedIndex = 0;
      loadVisualFolder({ append: false });
    }, 180);
  });

  $("#btn-load-more").addEventListener("click", () => loadVisualFolder({ append: true }));
  $("#dest-search").addEventListener("input", renderVisualDestinations);

  // 3-way Destination Root Switcher
  $("#btn-dest-current").addEventListener("click", () => {
    state.visualDestMode = "current";
    state.visualDestRoot = state.visualCurrentPath;
    loadVisualFolder({ append: false });
  });

  $("#btn-dest-parent").addEventListener("click", () => {
    if (!state.visualParentPath) return;
    state.visualDestMode = "parent";
    state.visualDestRoot = state.visualParentPath;
    loadVisualFolder({ append: false });
  });

  $("#btn-dest-other").addEventListener("click", () => {
    state.visualDestMode = "other";
    const other =
      state.visualRoots.find((r) => r.path !== state.visualCurrentPath && r.path !== state.visualBreadcrumbs[0]?.path) ||
      state.visualRoots[0];
    if (other) {
      state.visualDestRoot = other.path;
      loadVisualFolder({ append: false });
    }
  });

  $("#dest-other-root").addEventListener("change", (e) => {
    state.visualDestMode = "other";
    state.visualDestRoot = e.target.value;
    loadVisualFolder({ append: false });
  });

  $("#btn-mode-grid").addEventListener("click", () => {
    state.visualMode = "grid";
    $("#btn-mode-grid").classList.add("active");
    $("#btn-mode-speed").classList.remove("active");
    renderVisualContent();
  });

  $("#btn-mode-speed").addEventListener("click", () => {
    state.visualMode = "speed";
    $("#btn-mode-speed").classList.add("active");
    $("#btn-mode-grid").classList.remove("active");
    renderVisualContent();
  });

  $("#btn-select-all-visual").addEventListener("click", () => {
    state.visualItems.forEach((it) => state.visualSelected.add(it.path));
    renderVisualContent();
  });

  $("#btn-clear-selection").addEventListener("click", () => {
    state.visualSelected.clear();
    renderVisualContent();
  });

  $("#btn-speed-prev").addEventListener("click", () => {
    state.speedIndex--;
    renderVisualContent();
  });

  $("#btn-speed-skip").addEventListener("click", () => {
    state.speedIndex++;
    renderVisualContent();
  });

  $("#btn-speed-trash").addEventListener("click", moveSelectedToTrash);
  $("#btn-move-trash").addEventListener("click", moveSelectedToTrash);
  $("#btn-open-trash").addEventListener("click", () => {
    if (state.visualTrash?.exists) {
      openVisualFolder(state.visualTrash.path);
    }
  });

  $("#btn-visual-to-audit").addEventListener("click", () => {
    if (state.visualCurrentPath) {
      openAuditForFolder(state.visualCurrentPath, { autoScan: true });
    }
  });

  $("#btn-toggle-quickslice").addEventListener("click", () => toggleQuickSlicePanel());
  $("#btn-close-quickslice").addEventListener("click", () => toggleQuickSlicePanel(false));
  $$(".qs-preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => loadQuickSlicePlan(btn.dataset.preset));
  });
  $("#btn-apply-quickslice").addEventListener("click", applyQuickSlice);

  $("#btn-close-lightbox").addEventListener("click", closeLightbox);
  $("#btn-lightbox-prev").addEventListener("click", () => stepLightbox(-1));
  $("#btn-lightbox-next").addEventListener("click", () => stepLightbox(1));
  $("#lightbox-title").addEventListener("dblclick", (e) => {
    e.stopPropagation();
    const item = state.lightboxItems[state.lightboxIndex];
    if (!item) return;
    startInlineRename($("#lightbox-title"), {
      getPath: () => item.path,
      getName: () => item.name,
      onRenamed: (res) => {
        syncRenamedItemInState(res.old_path, res.path, res.name);
      },
    });
  });
  $("#speed-filename").addEventListener("dblclick", (e) => {
    e.stopPropagation();
    const item = state.visualItems[state.speedIndex];
    if (!item) return;
    startInlineRename($("#speed-filename"), {
      getPath: () => item.path,
      getName: () => item.name,
      onRenamed: (res) => {
        syncRenamedItemInState(res.old_path, res.path, res.name);
      },
    });
  });
  $("#lightbox-dup-toggle").addEventListener("click", () => {
    const item = state.lightboxItems[state.lightboxIndex];
    if (!item?.dupCard) return;
    const card = item.dupCard;
    const group = card.closest(".dup-group");
    const section = card.closest(".audit-section-card");
    setDupCardMoveState(card, card.dataset.move !== "1");
    if (group) updateDupGroupButton(group);
    if (section) updateAuditSectionCounters(section);
    renderLightboxCurrent();
  });
  $("#lightbox").addEventListener("click", (e) => {
    if (e.target === $("#lightbox")) closeLightbox();
  });
  window.addEventListener("scroll", hideHoverPreview, { passive: true });

  $("#btn-speed-undo").addEventListener("click", async () => {
    if (state.lastVisualRunId) {
      await performUndo(state.lastVisualRunId);
      state.lastVisualRunId = null;
    } else {
      toast("No recent visual move to undo.");
    }
  });

  $("#btn-new-folder").addEventListener("click", createNewVisualFolder);
  $("#new-folder-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") createNewVisualFolder();
  });

  $("#audit-folder-select").addEventListener("change", () => {
    if ($("#audit-folder-select").value !== state.auditCustomPath) {
      state.auditCustomPath = null;
    }
    refreshAuditSubfolders();
  });
  $("#btn-toggle-ignores").addEventListener("click", async () => {
    const drawer = $("#audit-ignores-drawer");
    const willOpen = drawer.classList.contains("hidden");
    drawer.classList.toggle("hidden", !willOpen);
    if (willOpen) await loadIgnoredGroupsList();
  });
  $("#btn-run-audit").addEventListener("click", runAudit);
  $("#btn-refresh-history").addEventListener("click", loadHistory);

  // Keyboard shortcuts (Lightbox, Grid mode, and Speed-Sort mode)
  document.addEventListener("keydown", (e) => {
    if (!$("#lightbox").classList.contains("hidden")) {
      if (e.key === "Escape" || e.key === " ") {
        e.preventDefault();
        closeLightbox();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        stepLightbox(-1);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        stepLightbox(1);
      }
      return;
    }

    if (!$("#tab-visual").classList.contains("active")) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;

    // Quick Look (Space) in Grid mode on hovered or single selected item
    if (e.key === " " && state.visualMode === "grid") {
      const target =
        state.hoveredItem ||
        (state.visualSelected.size === 1
          ? state.visualItems.find((it) => state.visualSelected.has(it.path))
          : null);
      if (target) {
        e.preventDefault();
        hideHoverPreview();
        const idx = Math.max(0, state.visualItems.indexOf(target));
        openLightbox(target, state.visualItems, idx);
      }
      return;
    }

    // Trash Review shortcut (X / Delete) works in both Grid and Speed-Sort
    if (e.key === "x" || e.key === "X" || e.key === "Delete") {
      if (state.visualMode === "speed" || state.visualSelected.size > 0) {
        e.preventDefault();
        moveSelectedToTrash();
        return;
      }
    }

    // Undo last visual move (Z) works in both modes
    if ((e.key === "z" || e.key === "Z") && state.lastVisualRunId) {
      e.preventDefault();
      performUndo(state.lastVisualRunId);
      state.lastVisualRunId = null;
      return;
    }

    if (state.visualMode !== "speed") return;

    if (e.key >= "1" && e.key <= "9") {
      const idx = Number(e.key) - 1;
      const pinned = getPinnedDestinationObjects();
      if (pinned[idx]) {
        e.preventDefault();
        moveVisualToFolder(pinned[idx].path, pinned[idx].name);
      }
    } else if (e.key === "s" || e.key === "S" || e.key === "ArrowRight") {
      e.preventDefault();
      state.speedIndex++;
      renderVisualContent();
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      state.speedIndex--;
      renderVisualContent();
    }
  });
}

(async function boot() {
  initEvents();
  try {
    await loadOverview();
  } catch (err) {
    toast(`Failed to load dashboard: ${err.message}`, { type: "error" });
  }
})();
