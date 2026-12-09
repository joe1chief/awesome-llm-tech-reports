/* Optional ReleaseUnit projection. Missing or stale identity never hides rows. */
((root) => {
  "use strict";

  const roles = ["flagship", "size_variant", "domain_finetune", "distilled", "intermediate_stage", "quantized"];
  let projection;
  async function load() {
    if (!projection) {
      projection = Promise.all(["data/release-units.json", "data/catalog-version.json"].map(async path => {
        const response = await fetch(path);
        if (!response.ok) throw new Error("Grouping identity could not be loaded");
        return response.json();
      })).then(([data, catalog]) => {
        if (data.version !== 1 || data.catalog_sha256 !== catalog.catalog_sha256 ||
            !/^[a-f0-9]{64}$/.test(data.catalog_sha256 ?? "") ||
            !data.variants || typeof data.variants !== "object" || Array.isArray(data.variants)) {
          throw new Error("Grouping identity does not match the catalog version");
        }
        const ids = new Map();
        for (const [id, pair] of Object.entries(data.variants)) {
          if (!/^[a-z0-9_-]+$/i.test(id) || !Array.isArray(pair) || pair.length !== 2 ||
              typeof pair[0] !== "string" || !pair[0].startsWith("ru:") || !roles.includes(pair[1])) {
            throw new Error("Invalid release identity");
          }
          ids.set(id, pair);
        }
        if (!ids.size) throw new Error("Empty release identity");
        return ids;
      }).catch(error => {
        projection = undefined; // allow a later retry
        throw error;
      });
    }
    return projection;
  }

  function select(rows, ids, identity, followUp = () => false) {
    const groups = new Map();
    for (const row of rows) {
      const pair = ids.get(identity(row));
      // Unmapped releases remain independent, including separate timeline events.
      const key = pair?.[0] ?? Symbol();
      const rank = (followUp(row) ? roles.length : 0) + (pair ? roles.indexOf(pair[1]) : 0);
      const group = groups.get(key);
      if (!group) groups.set(key, { row, rank, count: 1 });
      else {
        group.count++;
        if (rank < group.rank) {
          group.row = row;
          group.rank = rank;
        }
      }
    }
    return [...groups.values()];
  }

  function mount(host, onChange) {
    if (!host) return null;
    host.className = "release-grouping";
    host.setAttribute("role", "group");
    host.setAttribute("aria-label", "Release display mode");
    const all = document.createElement("button");
    const byUnit = document.createElement("button");
    const status = document.createElement("p");
    status.className = "release-grouping-status";
    status.setAttribute("role", "status");
    for (const [button, label, enabled] of [[byUnit, "Group by ReleaseUnit", false], [all, "Show All Releases", true]]) {
      button.type = "button";
      button.className = "release-grouping-button";
      button.textContent = label;
      button.setAttribute("aria-pressed", String(enabled));
    }
    host.replaceChildren(byUnit, all, status);
    let grouped = false;
    let pending = false;
    function apply(ids) {
      grouped = !!ids;
      all.setAttribute("aria-pressed", String(!grouped));
      byUnit.setAttribute("aria-pressed", String(grouped));
      onChange(ids, status);
    }
    all.addEventListener("click", () => {
      if (!pending && grouped) apply(null);
    });
    byUnit.addEventListener("click", async () => {
      if (pending || grouped) return;
      pending = true;
      host.setAttribute("aria-busy", "true");
      status.textContent = "Loading verified release groupings…";
      try {
        apply(await load());
      } catch {
        status.textContent = "Grouping is temporarily unavailable. All releases remain visible.";
      } finally {
        pending = false;
        host.removeAttribute("aria-busy");
      }
    });
    return status;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const host = document.getElementById("timeline-release-grouping");
    if (!host) return;
    const events = [...document.querySelectorAll(".timeline-event")];
    const years = [...document.querySelectorAll(".year")];
    const months = [...document.querySelectorAll(".month")];
    mount(host, (ids, status) => {
      const shown = ids ? new Set(select(events, ids, row => row.dataset.releaseId,
        row => row.dataset.releaseFollowUp === "1").map(group => group.row)) : new Set(events);
      for (const row of events) row.hidden = !shown.has(row);
      for (const month of months) {
        month.querySelector("[data-month-count]").textContent = month.querySelectorAll(".timeline-event:not([hidden])").length;
      }
      for (const year of years) {
        const count = year.querySelectorAll(".timeline-event:not([hidden])").length;
        year.querySelector("[data-raw-timeline-stats]").hidden = !!ids;
        const grouped = year.querySelector("[data-grouped-timeline-stats]");
        grouped.hidden = !ids;
        grouped.textContent = ids ? `Showing ${count} grouped timeline entries` : "";
      }
      status.textContent = ids ? `Showing ${shown.size} grouped entries from ${events.length} release events. Unmapped entries stay separate.` : "";
    });
  });
  root.ReleaseGrouping = { mount, select };
})(window);
