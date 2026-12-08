/**
 * LMSYS Head-to-Head Model Comparison Module (Arena Diff)
 */

window.ArenaCompare = (function() {
  let allModels = [];
  let modelA = null;
  let modelB = null;

  const PRESETS = [
    ["DeepSeek-R1", "Claude Sonnet 4.5"],
    ["GPT-5.4 Thinking", "Gemini 3 Pro"],
    ["GLM-5", "Qwen3-Max"],
    ["LongCat-2.0", "Kimi K2.5"],
    ["MiniMax M2.5", "GPT-5.3-Codex"]
  ];

  function init(models) {
    allModels = models;
    setupCompareModal();
  }

  function setupCompareModal() {
    const selectA = document.getElementById("compare-select-a");
    const selectB = document.getElementById("compare-select-b");
    const presetsContainer = document.getElementById("compare-presets");

    if (!selectA || !selectB) return;

    selectA.innerHTML = '<option value="">Select a model</option>';
    selectB.innerHTML = '<option value="">Select a model</option>';

    allModels.forEach(m => {
      const optA = document.createElement("option");
      optA.value = m.id;
      optA.textContent = `[${m.date}] ${m.org} - ${m.model}`;
      selectA.appendChild(optA);

      const optB = document.createElement("option");
      optB.value = m.id;
      optB.textContent = `[${m.date}] ${m.org} - ${m.model}`;
      selectB.appendChild(optB);
    });

    if (presetsContainer) {
      presetsContainer.innerHTML = "";
      PRESETS.forEach(([nameA, nameB]) => {
        const left = allModels.find(model => model.model.toLowerCase() === nameA.toLowerCase());
        const right = allModels.find(model => model.model.toLowerCase() === nameB.toLowerCase());
        if (!left || !right) return;
        const btn = document.createElement("button");
        btn.className = "compare-preset";
        btn.textContent = `${left.model} vs ${right.model}`;
        btn.onclick = () => openCompareModal(left.id, right.id);
        presetsContainer.appendChild(btn);
      });
    }

    selectA.onchange = (e) => {
      modelA = allModels.find(m => m.id === e.target.value) || null;
      renderComparison();
    };

    selectB.onchange = (e) => {
      modelB = allModels.find(m => m.id === e.target.value) || null;
      renderComparison();
    };
  }

  function openCompareModal(idA, idB) {
    const modal = document.getElementById("arena-compare-modal");
    if (!modal) return;

    window.App.openDialog(modal.id);

    const selectA = document.getElementById("compare-select-a");
    const selectB = document.getElementById("compare-select-b");

    if (idA) {
      modelA = allModels.find(m => m.id === idA) || null;
      if (selectA) selectA.value = idA;
    } else if (!modelA && allModels.length > 0) {
      modelA = allModels[0];
      if (selectA) selectA.value = modelA.id;
    }

    if (idB) {
      modelB = allModels.find(m => m.id === idB) || null;
      if (selectB) selectB.value = idB;
    } else if (!modelB && allModels.length > 1) {
      modelB = allModels[1];
      if (selectB) selectB.value = modelB.id;
    }

    renderComparison();
  }

  function closeCompareModal() {
    window.App.closeDialog("arena-compare-modal");
  }

  function renderComparison() {
    const container = document.getElementById("compare-content-matrix");
    if (!container) return;

    if (!modelA || !modelB) {
      container.innerHTML = '<p class="empty-state">Select two models to compare their highlights and sources.</p>';
      return;
    }

    const { escapeHtml, excerpt, documentTags, sourceActions } = window.App;
    const renderCard = (m, label) => `
      <article class="compare-card">
        <header>
          <p class="dialog-caption">${label} · ${escapeHtml(m.org)} · ${escapeHtml(m.date)}</p>
          <h3>${escapeHtml(m.model)}</h3>
          ${documentTags(m)}
        </header>
        <div class="document-tags">${m.tags.map(t => `<span class="table-tag">${escapeHtml(t)}</span>`).join("")}</div>
        <p class="dialog-quote">${escapeHtml(excerpt(m))}</p>
        ${sourceActions(m)}
      </article>`;

    container.innerHTML = `<div class="compare-cards">${renderCard(modelA, "Model A")}${renderCard(modelB, "Model B")}</div>`;
  }

  return {
    init,
    openCompareModal,
    closeCompareModal
  };
})();
