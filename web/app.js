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

function toast(message, { type = "info", undoRunId = null } = {}) {
  const container = $("#toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.innerHTML = `<span>${esc(message)}</span>`;

  if (undoRunId) {
    const btn = document.createElement("button");
    btn.className = "btn btn-secondary btn-sm";
    btn.textContent = "Undo";
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await performUndo(undoRunId);
      el.remove();
    });
    el.appendChild(btn);
  }

  container.appendChild(el);
  setTimeout(() => el.remove(), undoRunId ? 8500 : 4500);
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

  const audSel = $("#audit-profile-select");
  const prevAud = audSel.value;
  const profiles = state.overview?.profiles || [];
  audSel.innerHTML =
    `<option value="all">All Folders</option>` +
    profiles.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (${p.loose_count} loose)</option>`).join("");
  if (prevAud) audSel.value = prevAud;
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
  return loadVisualFolder({ append: false });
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
  const countText =
    state.visualTotalCount > items.length
      ? `Showing ${items.length} of ${state.visualTotalCount} items`
      : `${state.visualTotalCount} item${state.visualTotalCount === 1 ? "" : "s"}`;
  $("#visual-count-label").textContent = countText;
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
            <div class="thumb-name" title="${esc(item.name)}">${esc(item.name)}</div>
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
      if (item) openLightbox(item);
    });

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

function openLightbox(item) {
  const lb = $("#lightbox");
  const dims = item.dimensions ? `${item.dimensions[0]}×${item.dimensions[1]} · ` : "";
  $("#lightbox-title").textContent = item.name;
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
  lb.classList.remove("hidden");
}

function closeLightbox() {
  const lb = $("#lightbox");
  if (lb.classList.contains("hidden")) return;
  lb.classList.add("hidden");
  $("#lightbox-media").innerHTML = "";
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
  $("#speed-filename").textContent = item.name;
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

/* ---------------- AUDIT (DUPLICATES & ODDBALLS) ---------------- */

async function runAudit() {
  const profileId = $("#audit-profile-select").value || "all";
  const box = $("#audit-results");
  box.innerHTML = `<div class="empty-state card">Scanning loose files...</div>`;

  try {
    const data = await api(`/api/audit?profile=${encodeURIComponent(profileId)}`);
    const audits = data.audits || [];
    const html = audits.map(renderAuditSection).join("");
    box.innerHTML = html || `<div class="empty-state card">Nothing to report.</div>`;
    wireAuditActions();
  } catch (err) {
    box.innerHTML = `<div class="empty-state card">${esc(err.message)}</div>`;
  }
}

function renderAuditSection(audit) {
  const dupCount = audit.duplicate_groups.length;
  const oddCount = audit.oddballs.length;

  const dupsHtml = dupCount
    ? audit.duplicate_groups
        .map((g, gIdx) => {
          const extras = g.files.filter((f) => !f.keep_suggested).map((f) => f.path);
          return `
            <div class="dup-group">
              <div class="dup-group-head">
                <div>
                  <strong>${g.files.length} identical copies</strong>
                  <span class="muted"> · ${fmtBytes(g.size)} each (${fmtBytes(g.wasted_bytes)} extra)</span>
                </div>
                <button class="btn btn-secondary btn-sm btn-quarantine-dup"
                  data-root="${esc(audit.root)}"
                  data-files='${esc(JSON.stringify(extras))}'>
                  Move ${extras.length} extra copy(ies) → _Duplicates
                </button>
              </div>
              <div class="dup-files">
                ${g.files
                  .map((f) => {
                    const thumb = f.is_image
                      ? `<img src="/api/thumb?path=${encodeURIComponent(f.path)}&size=140" loading="lazy" alt="" />`
                      : "";
                    const tag = f.keep_suggested
                      ? `<span class="pill pill-green">Keep</span>`
                      : `<span class="pill pill-amber">Extra copy</span>`;
                    return `
                      <div class="dup-file-card">
                        ${thumb}
                        <div style="min-width:0;">
                          <div class="mono" style="word-break:break-all;">${esc(f.name)}</div>
                          <div class="muted" style="font-size:11px;margin:2px 0 4px;">${fmtDate(f.mtime)}</div>
                          ${tag}
                        </div>
                      </div>
                    `;
                  })
                  .join("")}
              </div>
            </div>
          `;
        })
        .join("")
    : `<p class="muted" style="margin:6px 0 0;">No exact duplicates among loose files.</p>`;

  const oddHtml = oddCount
    ? audit.oddballs
        .map((o) => {
          const btn = o.suggested_ext
            ? `<button class="btn btn-secondary btn-sm btn-add-ext" data-path="${esc(o.path)}" data-ext="${esc(o.suggested_ext)}">Rename → ${esc(o.name + o.suggested_ext)}</button>`
            : `<span class="muted" style="font-size:12px;">No automatic extension</span>`;
          return `
            <div class="oddball-row">
              <div>
                <span class="mono" style="font-weight:600;">${esc(o.name)}</span>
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
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <div>
          <h2 style="margin:0;">${esc(audit.profile_name)}</h2>
          <div class="muted" style="font-size:12px;">${esc(audit.root)} · ${audit.loose_count} loose files</div>
        </div>
        <div style="display:flex;gap:8px;">
          <span class="pill ${dupCount ? "pill-amber" : "pill-green"}">${dupCount} duplicate group(s)</span>
          <span class="pill ${oddCount ? "pill-accent" : ""}">${oddCount} extensionless</span>
        </div>
      </div>

      <div style="margin-top:14px;">
        <div class="dest-group-title">Exact Duplicates</div>
        ${dupsHtml}
      </div>

      <div style="margin-top:16px;">
        <div class="dest-group-title">Extensionless / Mystery Files</div>
        ${oddHtml}
      </div>
    </div>
  `;
}

function wireAuditActions() {
  $$(".btn-quarantine-dup").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const files = JSON.parse(btn.dataset.files);
      const root = btn.dataset.root;
      btn.disabled = true;
      try {
        const receipt = await api("/api/audit/quarantine-duplicates", {
          method: "POST",
          body: JSON.stringify({ root, files }),
        });
        toast(`Moved ${receipt.move_count} duplicate(s) to _Duplicates.`, {
          type: "success",
          undoRunId: receipt.run_id,
        });
        await runAudit();
        await loadOverview();
      } catch (err) {
        toast(err.message, { type: "error" });
        btn.disabled = false;
      }
    });
  });

  $$(".btn-add-ext").forEach((btn) => {
    btn.addEventListener("click", async () => {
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
        await runAudit();
        await loadOverview();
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

  $("#btn-close-lightbox").addEventListener("click", closeLightbox);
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

  $("#btn-run-audit").addEventListener("click", runAudit);
  $("#btn-refresh-history").addEventListener("click", loadHistory);

  // Keyboard shortcuts (Lightbox, Grid mode, and Speed-Sort mode)
  document.addEventListener("keydown", (e) => {
    if (!$("#lightbox").classList.contains("hidden")) {
      if (e.key === "Escape" || e.key === " ") {
        e.preventDefault();
        closeLightbox();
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
        openLightbox(target);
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
