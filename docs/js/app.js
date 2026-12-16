/**
 * Awesome LLM Technical Reports - LMSYS Exact Architecture & Controller
 */

window.App = (function() {
  let dataset = { metadata: {}, stats: {}, models: [] };
  let state = {
    archiveCategory: "all",
    archiveQuery: "",
    releaseGroups: null,
    groupingStatus: null,
    currentModel: null
  };

  const LAB_ICONS = {
    "DeepSeek": "DS",
    "OpenAI": "OA",
    "Anthropic": "AN",
    "Google": "GO",
    "Alibaba": "QW",
    "Zhipu AI": "GLM",
    "Meituan": "LC",
    "Tencent": "HY",
    "ByteDance": "BD",
    "MiniMax": "MM",
    "Moonshot AI": "KM",
    "Meta": "LL",
    "NVIDIA": "NV",
    "Microsoft": "MS",
    "StepFun": "ST",
    "InternLM": "IN",
    "OpenBMB": "BMB",
    "InclusionAI (Ant Group)": "ANT",
    "Allen AI": "AI2",
    "Hugging Face": "HF",
    "Snowflake": "SF",
    "xAI": "xAI",
    "Quark (Alibaba)": "QK"
  };

  async function init() {
    setupEventListeners();
    if (!await loadData()) return;
    renderOverview();
    renderLatestDocuments();
    renderTimeline();
    renderCatalog();
    renderArchiveFilterTabs();
    if (window.ReleaseGrouping) {
      state.groupingStatus = window.ReleaseGrouping.mount(document.getElementById("catalog-release-grouping"), (ids, status) => {
        state.releaseGroups = ids;
        state.groupingStatus = status;
        renderArchiveList();
      });
    }
    renderArchiveList();
    renderLeaderboard();
    renderOrganizations();
    if (window.ArenaCompare) {
      window.ArenaCompare.init(dataset.models);
    }
  }

  async function loadData() {
    try {
      const res = await fetch("data/models.json");
      if (!res.ok) throw new Error("Failed to load models.json");
      const loaded = await res.json();
      if (!Array.isArray(loaded.models) || !loaded.stats?.date_range) throw new Error("Invalid catalog");
      loaded.models = loaded.models.filter(model => /^[a-z0-9_-]+$/i.test(model.id));
      dataset = loaded;
      return true;
    } catch (err) {
      const status = document.getElementById("catalog-status");
      if (status) status.textContent = "The catalog could not be loaded. Reload the page to try again.";
      console.error("Error loading models:", err);
      return false;
    }
  }

  function documentLabel(model) {
    return {
      "technical report": "Technical report",
      "system card": "System card",
      "model card": "Model card",
      "official technical page": "Technical page"
    }[model.report_kind] || "Archived document";
  }

  function documentKind(model) {
    return { "technical report": "technical-report", "system card": "system-card",
      "model card": "model-card", "official technical page": "technical-page" }[model.report_kind] || "archive";
  }

  function documentTags(model, latest = false) {
    return `<div class="document-tags">
      <span class="document-chip" data-kind="${documentKind(model)}">${documentLabel(model)}</span>
      ${latest ? `<span class="latest-chip">Latest${model.is_milestone ? ' · Milestone' : ''}</span>` : model.is_milestone ? '<span class="milestone-chip">Milestone</span>' : ""}
    </div>`;
  }

  function excerpt(model) {
    return model.highlights || "No excerpt available. See the source document.";
  }

  function sourceActions(model) {
    const url = officialUrl(model.link);
    const official = url ? `<a class="source-chip" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${documentLabel(model)} →</a>` : "";
    return `<div class="source-actions">${official}${pdfAnchor(model)}
      <button type="button" class="source-chip" onclick="window.App.openCitation('${model.id}', this)">Cite</button>
    </div>`;
  }

  const dialogMotion = new WeakMap();

  function animateDialog(dialog, panel, frames, duration) {
    const style = getComputedStyle(dialog);
    const ms = Number.parseFloat(style.getPropertyValue(duration));
    if (matchMedia("(prefers-reduced-motion: reduce)").matches || !panel?.animate || !ms) return null;
    dialogMotion.get(dialog)?.cancel();
    const animation = panel.animate(frames, { duration: ms, easing: style.getPropertyValue("--ease-out").trim() });
    dialogMotion.set(dialog, animation);
    return animation;
  }

  function openDialog(id, origin = document.activeElement) {
    const dialog = document.getElementById(id);
    if (!dialog || dialog.open) return;
    dialog.showModal();
    const panel = dialog.firstElementChild;
    if (origin?.getBoundingClientRect && panel) {
      const trigger = origin.getBoundingClientRect(), box = panel.getBoundingClientRect();
      const anchor = (n, d) => Math.max(0, Math.min(100, d ? 100 * n / d : 50));
      panel.style.transformOrigin = `${anchor(trigger.left + trigger.width / 2 - box.left, box.width)}% ${anchor(trigger.top + trigger.height / 2 - box.top, box.height)}%`;
    }
    animateDialog(dialog, panel, [{ opacity: 0, transform: "scale(.96)" }, { opacity: 1, transform: "scale(1)" }], "--dur-panel");
  }

  function closeDialog(id) {
    const dialog = document.getElementById(id);
    if (!dialog?.open || dialog.dataset.closing) return;
    const animation = animateDialog(dialog, dialog.firstElementChild,
      [{ opacity: 1, transform: "scale(1)" }, { opacity: 0, transform: "scale(.96)" }], "--dur-panel-exit");
    if (!animation) { dialog.close(); return; }
    dialog.dataset.closing = "true";
    animation.finished.catch(() => {}).then(() => {
      delete dialog.dataset.closing;
      if (dialog.open) dialog.close();
    });
  }

  function renderOverview() {
    const stats = dataset.stats;
    const { start, end } = stats.date_range;
    const [firstYear, firstMonth] = start.split("-").map(Number);
    const [lastYear, lastMonth] = end.split("-").map(Number);
    const months = (lastYear - firstYear) * 12 + lastMonth - firstMonth + 1;
    const values = {
      "summary-documents": dataset.models.length,
      "summary-organizations": stats.total_orgs,
      "summary-coverage": months,
      "summary-milestones": stats.milestones_count
    };
    for (const [id, value] of Object.entries(values)) {
      const element = document.getElementById(id);
      if (element) element.textContent = value;
    }
  }

  function renderLatestDocuments() {
    const status = document.getElementById("catalog-status");
    const container = document.getElementById("latest-documents");
    if (container) {
      const documentDate = model => model.document_published_on || model.released_on || model.date;
      const latest = [...dataset.models].sort((left, right) => documentDate(right).localeCompare(documentDate(left)));
      // One entry per publisher in this preview; the catalog retains every variant.
      const publishers = new Set();
      const selected = latest.filter(model => {
        if (publishers.has(model.org)) return false;
        publishers.add(model.org);
        return true;
      }).slice(0, 3);
      if (status) {
        status.hidden = selected.length > 0;
        if (!status.hidden) status.textContent = "No model documents are available.";
      }
      container.innerHTML = selected.map((model, index) => `
        <article class="hero-blog-card">
          ${documentTags(model, index === 0)}
          <h3 class="hero-blog-card-title">${escapeHtml(model.model)}</h3>
          <p class="hero-blog-card-excerpt clamp-excerpt">${escapeHtml(excerpt(model))}</p>
          <div class="hero-blog-card-meta"><span>${escapeHtml(model.org)} · ${escapeHtml(documentDate(model))}</span>
            <button type="button" class="source-chip" onclick="window.App.openDrawer('${model.id}', this)">Inspect document</button>
          </div>
        </article>
      `).join("");
    }
  }

  function setupEventListeners() {
    const searchInput = document.getElementById("archive-search-input");
    if (searchInput) {
      let timeout = null;
      searchInput.addEventListener("input", (e) => {
        clearTimeout(timeout);
        timeout = setTimeout(() => {
          state.archiveQuery = e.target.value.trim().toLowerCase();
          renderArchiveList();
        }, 150);
      });
    }

    for (const dialog of document.querySelectorAll("dialog.lmsys-modal-overlay")) {
      dialog.addEventListener("cancel", event => {
        event.preventDefault();
        closeDialog(dialog.id);
      });
    }
  }

  function searchLab(labName) {
    state.archiveQuery = labName.toLowerCase();
    const searchInput = document.getElementById("archive-search-input");
    if (searchInput) searchInput.value = labName;
    renderArchiveList();
  }

  function renderOrganizations() {
    const container = document.getElementById("catalog-organizations");
    if (!container) return;
    const names = Object.keys(dataset.stats.org_breakdown).sort((left, right) => left.localeCompare(right));
    for (const [index, name] of names.entries()) {
      if (index) container.append(" · ");
      const link = document.createElement("a");
      link.href = "#archive";
      link.textContent = name;
      link.addEventListener("click", () => searchLab(name));
      container.append(link);
    }
  }

  function escapeHtml(value) {
    const entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
    return String(value ?? "").replace(/[&<>"']/g, character => entities[character]);
  }

  function officialUrl(value) {
    try {
      const url = new URL(value);
      return url.protocol === "https:" && !url.username && !url.password ? url.href : "";
    } catch {
      return "";
    }
  }

  function getPdfUrl(filePath) {
    if (!/^(?:20\d{2}\/[a-z0-9_]+|pdf)\/[A-Za-z0-9_.()-]+\.pdf$/.test(filePath)) return "";
    return "https://raw.githubusercontent.com/joe1chief/awesome-llm-tech-reports/main/" + filePath;
  }

  function modelPdfUrl(model) {
    const archive = getPdfUrl(model.file);
    if (archive) return archive;
    const verified = officialUrl(model.pdf_url);
    if (verified) return verified;
    const source = officialUrl(model.link);
    if (!source) return "";
    const url = new URL(source);
    if (url.hostname === "arxiv.org") {
      const paper = url.pathname.match(/^\/(?:abs|html|pdf)\/(\d{4}\.\d{4,5}(?:v[1-9]\d*)?)(?:\.pdf)?\/?$/);
      if (paper) return "https://arxiv.org/pdf/" + paper[1];
    }
    // The Hub documents a raw /resolve/ endpoint for a /blob/ file URL.
    if (url.hostname === "huggingface.co" && url.pathname.includes("/blob/")) {
      const file = url.pathname.match(/^(\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)\/blob\/(.+[.]pdf)$/i);
      if (!file) return "";
      url.pathname = file[1] + "/resolve/" + file[2];
      return url.href;
    }
    // A GitHub blob is HTML; use only a known raw PDF URL or verified metadata.
    if (url.hostname === "github.com" && url.pathname.includes("/blob/")) return "";
    return /\.pdf$/i.test(url.pathname) ? source : "";
  }

  function pdfAnchor(model) {
    const url = modelPdfUrl(model);
    if (!url) return "";
    const label = getPdfUrl(model.file) ? "Archived PDF" : "PDF";
    return `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="source-chip">${label}</a>`;
  }

  function getLabIcon(org) {
    const code = LAB_ICONS[org] || org.slice(0, 2).toUpperCase();
    return `
      <div class="org-stamp">
        ${escapeHtml(code)}
      </div>
    `;
  }

  /* ==========================================================================
     1. Milestone Alternating Timeline (LMSYS exact .timeline, .tl-row)
     ========================================================================== */
  function renderTimeline() {
    const container = document.getElementById("timeline-flow-container");
    if (!container) return;

    // Filter top milestone models across the timeline
    const timelineModels = dataset.models.filter(m => m.is_milestone).slice(0, 16);

    let html = '';
    timelineModels.forEach((m, idx) => {
      const isLeft = idx % 2 === 0;

      const cardHtml = `
        <article class="tl-card">
          ${documentTags(m)}
          <h3 class="tl-name">${escapeHtml(m.model)}</h3>
          <p class="tl-desc clamp-excerpt">${escapeHtml(excerpt(m))}</p>
          <div class="tl-meta"><span>${escapeHtml(m.org)} · ${escapeHtml(m.date)}</span>
            <button type="button" class="source-chip" onclick="window.App.openDrawer('${m.id}', this)">Inspect document</button>
          </div>
        </article>
      `;
      if (isLeft) {
        html += `
          <div class="tl-row">
            <div class="tl-left">${cardHtml}</div>
            <div class="tl-icon-col">
              <div class="tl-icon">
                ${getLabIcon(m.org)}
              </div>
            </div>
            <div class="tl-right"><div class="tl-card tl-card-empty"></div></div>
          </div>
        `;
      } else {
        html += `
          <div class="tl-row">
            <div class="tl-left"><div class="tl-card tl-card-empty"></div></div>
            <div class="tl-icon-col">
              <div class="tl-icon">
                ${getLabIcon(m.org)}
              </div>
            </div>
            <div class="tl-right">${cardHtml}</div>
          </div>
        `;
      }
    });

    container.innerHTML = html;
  }

  /* ==========================================================================
     2. Categorized Catalog (LMSYS /projects exact .projects-grid, .project-card)
     ========================================================================== */
  function renderCatalog() {
    const categories = [
      { id: "catalog-grid-reasoning", tag: "Reasoning / CoT", limit: 6 },
      { id: "catalog-grid-agent", tag: "Agent & Coding", limit: 6 },
      { id: "catalog-grid-multimodal", tag: "Vision & Multimodal", limit: 6 },
      { id: "catalog-grid-medical", tag: "Medical & Science", limit: 6 }
    ];

    categories.forEach(cat => {
      const container = document.getElementById(cat.id);
      if (!container) return;

      const models = dataset.models.filter(m => m.tags.includes(cat.tag)).slice(0, cat.limit);

      container.innerHTML = models.map(m => `
        <article class="project-card">
          <div class="project-card-top">
            ${getLabIcon(m.org)}
            <div class="project-card-info">
              ${documentTags(m)}
              <h4 class="project-card-name">${escapeHtml(m.model)}</h4>
              <p class="project-card-desc clamp-excerpt">${escapeHtml(excerpt(m))}</p>
            </div>
          </div>
          <div class="project-card-footer">
            <span class="project-card-model-info">${escapeHtml(m.org)} · ${escapeHtml(m.date)}</span>
            <button type="button" class="source-chip" onclick="window.App.openDrawer('${m.id}', this)">Inspect document</button>
          </div>
        </article>
      `).join("");
    });
  }

  /* ==========================================================================
     3. Searchable Reports Archive (LMSYS /blog exact .blog-item-full)
     ========================================================================== */
  function renderArchiveFilterTabs() {
    const container = document.getElementById("archive-filter-tabs");
    if (!container) return;

    const tabs = [
      { id: "all", label: "All" },
      { id: "Reasoning / CoT", label: "Reasoning" },
      { id: "Agent & Coding", label: "Coding & Agent" },
      { id: "Vision & Multimodal", label: "Multimodal" },
      { id: "Video", label: "Video" },
      { id: "Audio & Speech", label: "Audio" },
      { id: "Medical & Science", label: "Medical" },
      { id: "Open Weights", label: "Open Weights" }
    ];

    container.innerHTML = tabs.map(t => `
      <button type="button" onclick="window.App.setArchiveCategory('${t.id}')" aria-pressed="${state.archiveCategory === t.id}" class="blog-tab ${state.archiveCategory === t.id ? 'active' : ''}">
        ${t.label}
      </button>
    `).join('');
  }

  function setArchiveCategory(catId) {
    const restoreFocus = document.activeElement?.classList.contains("blog-tab");
    state.archiveCategory = catId;
    renderArchiveFilterTabs();
    if (restoreFocus) document.querySelector("#archive-filter-tabs .blog-tab.active")?.focus();
    renderArchiveList();
  }

  function renderArchiveList() {
    const container = document.getElementById("archive-list-container");
    if (!container) return;

    let list = [...(dataset.models || [])];

    if (state.archiveCategory !== "all") {
      list = list.filter(m => m.tags.includes(state.archiveCategory));
    }

    if (state.archiveQuery) {
      const q = state.archiveQuery;
      list = list.filter(m =>
        m.model.toLowerCase().includes(q) ||
        m.org.toLowerCase().includes(q) ||
        (m.highlights || "").toLowerCase().includes(q) ||
        m.date.toLowerCase().includes(q) ||
        m.tags.some(t => t.toLowerCase().includes(q))
      );
    }

    const entries = state.releaseGroups
      ? window.ReleaseGrouping.select(list, state.releaseGroups, m => m.id)
      : list.map(row => ({ row, count: 1 }));
    if (state.groupingStatus) {
      state.groupingStatus.textContent = state.releaseGroups
        ? `Showing ${entries.length} grouped entries from ${list.length} matching documents.`
        : "";
    }
    if (list.length === 0) {
      container.innerHTML = `<p class="empty-state">No matching documents. Try another keyword or filter.</p>`;
      return;
    }

    container.innerHTML = entries.map(({row: m, count}) => `
      <article class="blog-item-full">
        ${documentTags(m)}
        <h3 class="blog-item-title"><button type="button" class="catalog-model-button" onclick="window.App.openDrawer('${m.id}', this)">${escapeHtml(m.model)}</button></h3>
        ${count > 1 ? `<p class="release-grouping-count">${count} matching release variants</p>` : ""}
        <p class="blog-item-excerpt clamp-excerpt">${escapeHtml(excerpt(m))}</p>
        <div class="blog-item-meta">
          <span>${escapeHtml(m.org)} · ${escapeHtml(m.date)}</span>
          ${sourceActions(m)}
        </div>
      </article>
    `).join("");
  }

  /* ==========================================================================
     4. Leaderboard Table
     ========================================================================== */
  function renderLeaderboard() {
    const tbody = document.getElementById("leaderboard-table-body");
    const countEl = document.getElementById("table-results-count");
    if (!tbody) return;

    if (countEl) countEl.textContent = `${dataset.models.length} documented models`;

    tbody.innerHTML = dataset.models.map(m => `
      <tr>
        <td><button type="button" class="catalog-model-button" onclick="window.App.openDrawer('${m.id}', this)">${escapeHtml(m.model)}</button>
          ${m.is_milestone ? '<span class="milestone-chip">★ Milestone</span>' : ''}</td>
        <td><span class="org-chip">${escapeHtml(m.org)}</span></td>
        <td class="mono">${escapeHtml(m.date)}</td>
        <td><p class="clamp-excerpt">${escapeHtml(excerpt(m))}</p></td>
        <td><div class="document-tags">${m.tags.slice(0, 2).map(t => `<span class="table-tag">${escapeHtml(t)}</span>`).join("")}</div></td>
        <td>${sourceActions(m)}</td>
      </tr>
    `).join("");
  }

  /* ==========================================================================
     5. Model Spec Sheet Drawer
     ========================================================================== */
  function openDrawer(modelId, trigger) {
    const model = dataset.models.find(m => m.id === modelId);
    if (!model) return;
    state.currentModel = model;

    const titleEl = document.getElementById("drawer-title");
    const orgEl = document.getElementById("drawer-org");
    const dateEl = document.getElementById("drawer-date");
    const tagsEl = document.getElementById("drawer-tags");
    const highlightsEl = document.getElementById("drawer-highlights");
    const officialLinkEl = document.getElementById("drawer-official-link");
    const pdfLinkEl = document.getElementById("drawer-pdf-link");
    const bibtexEl = document.getElementById("drawer-bibtex");

    if (titleEl) titleEl.textContent = model.model;
    if (orgEl) orgEl.textContent = model.org;
    if (dateEl) dateEl.textContent = model.released_on || model.date;
    if (tagsEl) {
      tagsEl.innerHTML = model.tags.map(t => `<span class="table-tag">${escapeHtml(t)}</span>`).join('');
    }
    if (highlightsEl) highlightsEl.textContent = excerpt(model);
    if (officialLinkEl) {
      const url = officialUrl(model.link);
      if (url) officialLinkEl.href = url;
      else officialLinkEl.removeAttribute("href");
      officialLinkEl.hidden = !url;
      officialLinkEl.textContent = documentLabel(model) + " →";
    }
    if (pdfLinkEl) {
      const pdf = modelPdfUrl(model);
      if (pdf) pdfLinkEl.href = pdf;
      else pdfLinkEl.removeAttribute("href");
      pdfLinkEl.textContent = getPdfUrl(model.file) ? "Archived PDF" : "PDF";
      pdfLinkEl.hidden = !pdf;
    }
    if (bibtexEl) bibtexEl.textContent = generateBibtex(model);

    openDialog("model-spec-drawer", trigger);
  }

  function closeDrawer() {
    closeDialog("model-spec-drawer");
  }

  function openCitation(modelId, trigger) {
    const model = dataset.models.find(m => m.id === modelId);
    if (!model) return;
    document.getElementById("citation-bibtex").textContent = generateBibtex(model);
    document.getElementById("citation-feedback").textContent = "";
    document.getElementById("citation-copy").onclick = () => copyCitation(modelId, "citation-feedback");
    openDialog("citation-modal", trigger);
  }

  function closeCitation() { closeDialog("citation-modal"); }

  function generateBibtex(model) {
    const citeKey = `${model.org.replace(/[^a-zA-Z]/g, '').toLowerCase()}${model.year}${model.model.replace(/[^a-zA-Z0-9]/g, '').toLowerCase()}`;
    const type = model.report_kind === "technical report" ? "techreport" : "misc";
    const published = (model.document_published_on || model.date).split("-");
    return `@${type}{${citeKey},
  title={${model.model} — ${documentLabel(model)}},
  author={${model.org}},
  year={${published[0]}},
  month={${Number(published[1])}},
  url={${model.link}}
}`;
  }

  function copyCitation(modelId, feedbackId) {
    const model = dataset.models.find(m => m.id === modelId) || state.currentModel;
    if (!model) return;

    const bibtex = generateBibtex(model);
    const feedback = document.getElementById(feedbackId);
    const message = value => { if (feedback) feedback.textContent = value; else showToast(value); };
    if (!navigator.clipboard?.writeText) { message("Clipboard unavailable. Select and copy the BibTeX text."); return; }
    navigator.clipboard.writeText(bibtex).then(() => {
      message("BibTeX copied.");
    }).catch(() => { message("Clipboard unavailable. Select and copy the BibTeX text."); });
  }

  function showToast(message) {
    const container = document.getElementById("toast-container");
    if (!container) return;

    const toast = document.createElement("div");
    toast.className = "lmsys-toast";
    toast.textContent = message;

    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      setTimeout(() => toast.remove(), 250);
    }, 2600);
  }

  return {
    init,
    setArchiveCategory,
    searchLab,
    openDrawer,
    closeDrawer,
    copyCitation,
    openCitation,
    closeCitation,
    openDialog,
    closeDialog,
    excerpt,
    documentTags,
    sourceActions,
    getPdfUrl,
    modelPdfUrl,
    pdfAnchor,
    officialUrl,
    documentLabel,
    escapeHtml,
    showToast
  };
})();

document.addEventListener("DOMContentLoaded", () => {
  window.App.init();
});
