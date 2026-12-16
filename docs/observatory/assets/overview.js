/* Evidence Atlas overview — counts describe the snapshot, not undisclosed adoption. */
(() => {
  'use strict';

  const pane = document.getElementById('v22-overview');
  const home = document.getElementById('v22-observatory-kpis');
  if (!pane && !home) return;

  const domains = { data: 'Data', algorithm: 'Algorithm', infrastructure: 'Infrastructure', evaluation: 'Evaluation' };
  const tiers = {
    tier_1_full_report: 'Tier 1 · Full report',
    tier_2_system_card_or_blog: 'Tier 2 · System card / technical page',
    tier_3_model_card: 'Tier 3 · Model card',
    tier_4_stub_or_empty: 'Tier 4 · Stub or unavailable',
  };
  const trackedStances = new Set(['adopted_production', 'ablated_rejected', 'baseline_compared', 'cited_only']);
  const fmt = new Intl.NumberFormat('en');
  const percent = new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 1 });
  const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 2 });
  const loading = async (url) => {
    const r = await fetch(url);
    if (!r.ok) throw new Error(r.statusText);
    return r.json();
  };
  const build = (tag, text, css) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (css) n.className = css;
    return n;
  };
  const append = (p, ...nodes) => p.append(...nodes);
  const item = (p, tag, text, css) => {
    const n = build(tag, text, css);
    p.append(n);
    return n;
  };
  const keyMap = (rows, key) => new Map(rows.map(row => [row[key], row]));
  const dateVal = value => Date.parse(value.length === 7 ? `${value}-01` : value);
  const yearMonth = date => date.toISOString().slice(0, 7);
  const moveMonth = (month, months) => {
    const [y, m] = month.split('-').map(Number);
    return yearMonth(new Date(Date.UTC(y, m - 1 + months, 1)));
  };
  const ratio = (n, d) => d ? percent.format(n / d) : 'N/A';
  const token = () => globalThis.ARCHIVAL_TOKENS;

  function ontology(a) {
    const units = keyMap(a.units, 'release_unit_id');
    const docs = keyMap(a.documents, 'doc_id');
    const variants = keyMap(a.variants, 'variant_id');
    const concepts = keyMap(a.taxonomy, 'concept_id');
    const evidence = keyMap(a.evidence.filter(x => x.verified_in_source === true && x.verbatim_quote?.trim()
      && !['unknown', 'conflict'].includes(x.source_type)), 'evidence_id');
    const docBindings = new Map();
    for (const v of a.variants) {
      const key = JSON.stringify([v.release_unit_id, v.document_id]);
      if (!docBindings.has(key)) docBindings.set(key, new Set());
      docBindings.get(key).add(v.variant_id);
    }
    const verifiedRow = row => {
      const linked = docBindings.get(JSON.stringify([row.release_unit_id, row.doc_id]));
      return units.has(row.release_unit_id) && !!linked && (!row.variant_id || linked.has(row.variant_id))
        && row.evidence_ids?.length > 0 && row.evidence_ids.every(id => evidence.get(id)?.doc_id === row.doc_id);
    };
    const facts = a.facts.filter(r => verifiedRow(r) && concepts.has(r.concept_id));
    const factIDs = keyMap(facts, 'fact_id');
    // A prefiltered adoption fact is not a Layer 2 edge; both must agree.
    const edges = (a.technical_kg?.edges || []).filter(e => {
      const stance = e.relation === 'adopts' ? 'adopted_production'
        : (['ablated_rejected', 'rejects_in_ablation'].includes(e.relation) ? 'ablated_rejected' : null);
      return stance && e.fact_ids?.length > 0 && e.evidence_ids?.length > 0
        && e.evidence_ids.every(id => evidence.has(id))
        && e.fact_ids.every(id => {
          const f = factIDs.get(id);
          return f?.stance === stance && f.release_unit_id === e.release_unit_id && f.concept_id === e.concept_id;
        });
    });
    return { units, docs, variants, concepts, evidence, facts, edges, factIDs, verifiedRow };
  }

  function kpis(root, a, o, live) {
    const list = build('dl', undefined, 'v22-kpis');
    const lines = [
      ['Canonical ReleaseUnits', a.units.length],
      ['Raw Catalog Releases', live ?? a.variants.length],
      ['Verified Evidence Quotes', o.evidence.size],
      ['Organizations Covered', new Set(a.units.map(x => x.publisher).filter(Boolean)).size],
      ['Tracked Concepts', a.taxonomy.length],
    ];
    for (const [name, count] of lines) {
      const box = item(list, 'div');
      append(box, build('dt', name), build('dd', fmt.format(count)));
    }
    const burden = new Set(o.facts.map(x => x.release_unit_id)).size;
    const note = `Evidence snapshot ${a.metadata.as_of}: N = ${fmt.format(a.units.length)} ReleaseUnits; ${fmt.format(a.variants.length)} raw releases in this snapshot. ${fmt.format(burden)} units have verified concept facts. Organizations are snapshot publisher labels. The raw catalog tile uses the current catalog when available.`;
    append(root, list, build('p', note, 'v22-method'));
  }

  function table(container, caption, headers, rows) {
    if (!rows.length) return;
    const details = item(container, 'details', undefined, 'v22-data-table');
    item(details, 'summary', caption);
    const holder = item(details, 'div', undefined, 'v22-table-wrap');
    const t = item(holder, 'table');
    const row = item(item(t, 'thead'), 'tr');
    headers.forEach(x => { const th = item(row, 'th', x); th.scope = 'col'; });
    const tbody = item(t, 'tbody');
    for (const vals of rows) {
      const tr = item(tbody, 'tr');
      vals.forEach((x, n) => {
        const cell = item(tr, n ? 'td' : 'th', String(x));
        if (!n) cell.scope = 'row';
      });
    }
  }

  function chooser(container, title, options, initial, onChange) {
    const label = item(container, 'label');
    item(label, 'span', `${title} `);
    const select = item(label, 'select');
    for (const [id, name] of options) {
      const opt = build('option', name);
      opt.value = id;
      select.add(opt);
    }
    select.value = initial;
    select.addEventListener('change', () => onChange(select.value));
    return select;
  }

  function chart(container, name, height, option) {
    if (!globalThis.echarts || !token()) {
      item(container, 'p', 'Interactive figure is unavailable. Use the data table below.', 'v22-method');
      return;
    }
    const node = item(container, 'div', undefined, 'v22-chart');
    node.setAttribute('role', 'img');
    node.setAttribute('aria-label', name);
    node.style.height = `${height}px`;
    node.style.width = '100%';
    const c = globalThis.echarts.init(node, 'archival-observatory', { renderer: 'svg' });
    c.setOption({ animation: false, ...option });
    let previousWidth = node.clientWidth;
    const resize = () => {
      const width = node.clientWidth;
      if (width && width !== previousWidth) {
        previousWidth = width;
        c.resize({width});
      }
    };
    if (globalThis.ResizeObserver) {
      const ro = new ResizeObserver(resize);
      ro.observe(node);
      node._v22Cleanup = () => { ro.disconnect(); c.dispose(); };
    } else {
      window.addEventListener('resize', resize);
      node._v22Cleanup = () => { window.removeEventListener('resize', resize); c.dispose(); };
    }
  }

  function clearCharts(target) {
    target.querySelectorAll('.v22-chart').forEach(n => n._v22Cleanup?.());
    target.replaceChildren();
  }

  function canonicalDisclosure(a) {
    return (a.statistics?.disclosure_matrix || []).filter(r => r.N > 0);
  }

  function rawDisclosure(a, o) {
    const seen = new Map();
    for (const f of o.facts) {
      if (!trackedStances.has(f.stance) || !f.variant_id) continue;
      const row = o.variants.get(f.variant_id);
      if (!row || row.release_unit_id !== f.release_unit_id || row.document_id !== f.doc_id) continue;
      if (!seen.has(f.variant_id)) seen.set(f.variant_id, new Set());
      o.concepts.get(f.concept_id).domains.forEach(d => seen.get(f.variant_id).add(d));
    }
    const rollup = new Map();
    for (const row of a.variants) {
      const tier = o.docs.get(row.document_id)?.disclosure_tier || 'unknown';
      const organization = row.publisher || 'Unknown publisher';
      for (const domain of Object.keys(domains)) {
        const k = JSON.stringify([organization, tier, domain]);
        if (!rollup.has(k)) rollup.set(k, { organization, disclosure_tier: tier, domain, N: 0, observed: 0 });
        const bucket = rollup.get(k);
        bucket.N += 1;
        bucket.observed += Number(seen.get(row.variant_id)?.has(domain) || false);
      }
    }
    return Array.from(rollup.values()).map(b => ({ ...b, unknown: b.N - b.observed }));
  }

  function disclosure(root, a, o) {
    const section = item(root, 'section', undefined, 'v22-panel');
    item(section, 'h2', '01 / Catalog & Disclosure');
    const controls = item(section, 'div', undefined, 'v22-controls');
    let grain = 'unit';
    let tier = 'all';
    let organization = 'all';
    const body = item(section, 'div');
    let orgSelect;
    const render = () => {
      clearCharts(body);
      const all = grain === 'unit' ? canonicalDisclosure(a) : rawDisclosure(a, o);
      const rows = all.filter(b => (tier === 'all' || b.disclosure_tier === tier)
        && (organization === 'all' || b.organization === organization));
      const labels = Array.from(new Set(rows.map(x => x.organization))).sort();
      const totals = rows.reduce((r, x) => [r[0] + x.N, r[1] + x.unknown], [0, 0]);
      const denom = rows.filter(x => x.domain === 'data').reduce((n, x) => n + x.N, 0);
      const methodology = a.statistics?.methodology?.release_window || {};
      item(body, 'p', `${grain === 'unit' ? 'ReleaseUnit' : 'Release rows'} · N = ${fmt.format(denom)} · ${methodology.start_month || 'First release'} to ${methodology.end_date || a.metadata.as_of} · ${ratio(totals[1], totals[0])} not disclosed or not yet verified across domain slots.`, 'v22-method');
      item(body, 'p', grain === 'unit'
        ? 'Each unit uses its best available document tier. A colored cell means some verified domain evidence, not that the technology was adopted.'
        : 'Raw rows count verified facts explicitly tied to that row; family-level evidence is not projected onto size variants or checkpoints.', 'v22-method');
      if (!rows.length) { item(body, 'p', 'No records in this slice.', 'v22-empty'); return; }
      const positions = new Map(labels.map((x, i) => [x, i]));
      const domainNames = Object.keys(domains);
      const data = new Map();
      for (const b of rows) {
        const k = JSON.stringify([b.organization, b.domain]);
        const existing = data.get(k) || { ...b, N: 0, observed: 0, unknown: 0 };
        existing.N += b.N; existing.observed += b.observed; existing.unknown += b.unknown;
        data.set(k, existing);
      }
      const tiles = Array.from(data.values()).map(b => ({
        value: [domainNames.indexOf(b.domain), positions.get(b.organization), b.observed / b.N],
        entry: b,
        ...(b.observed === 0 && token() ? { itemStyle: { color: token().stances.not_disclosed.fill } } : {}),
      }));
      chart(body, 'Organization by domain evidence coverage heatmap', Math.max(270, 106 + labels.length * 24), {
        grid: {left: 114, right: 15, top: 30, bottom: 59},
        tooltip: { renderMode: 'richText', confine: true, formatter: ({data: {entry: e}}) => `${e.organization} · ${domains[e.domain]}\nN = ${e.N}\n${e.observed} verified / ${e.unknown} not disclosed or not yet verified` },
        xAxis: { type: 'category', data: domainNames.map(k => domains[k]), axisLabel: { hideOverlap: false, interval: 0, formatter: name => name === 'Infrastructure' ? 'Infra.' : name, fontSize: 10 } },
        yAxis: { type: 'category', inverse: true, data: labels, axisLabel: { interval: 0, width: 105, overflow: 'truncate', fontSize: 10 } },
        visualMap: { min: 0, max: 1, calculable: false, orient: 'horizontal', left: 'center', bottom: 5,
          formatter: value => percent.format(value), inRange: { color: token()?.ramps.prussian } },
        series: [{ type: 'heatmap', data: tiles, itemStyle: { borderWidth: 0.5, borderColor: token()?.ink.paper }, emphasis: { itemStyle: { borderWidth: 1, borderColor: token()?.ink.primary } } }],
        media: [{ query: { maxWidth: 430 }, option: { grid: { left: 78 }, yAxis: { axisLabel: { width: 70 } } } }],
      });
      table(body, 'Read the coverage table', ['Organization', 'Tier', 'Domain', 'N', 'Verified', 'Not disclosed / unverified'],
        rows.map(b => [b.organization, tiers[b.disclosure_tier] || b.disclosure_tier, domains[b.domain], b.N, b.observed, `${b.unknown} (${ratio(b.unknown,b.N)})`]));
    };
    chooser(controls, 'Count by', [['unit', 'ReleaseUnits (Canonical)'], ['rows', 'Raw Releases']], grain, v => { grain = v; render(); });
    chooser(controls, 'Document tier', [['all', 'All tiers'], ...Object.entries(tiers)], tier, v => { tier = v; render(); });
    const orgs = Array.from(new Set([...a.units, ...a.variants].map(x => x.publisher).filter(Boolean))).sort();
    orgSelect = chooser(controls, 'Organization', [['all', 'All organizations'], ...orgs.map(x => [x, x])], organization, v => { organization = v; render(); });
    orgSelect.setAttribute('aria-label', 'Filter disclosure matrix by organization');
    render();
  }

  function scale(root, a, o) {
    const section = item(root, 'section', undefined, 'v22-panel');
    item(section, 'h2', '02 / Model scale and context');
    const controls = item(section, 'div', undefined, 'v22-controls');
    const body = item(section, 'div');
    const names = { total_params: 'Total parameters', active_params: 'Active parameters' };
    const groups = new Map();
    const architectures = Object.assign(Object.create(null), {
      sparse_mixture_of_experts: 'MoE',
      attention_recurrence_hybrid: 'Hybrid',
      dense_transformer: 'Dense',
    });
    const methods = new Map();
    const architecture = new Map();
    for (const edge of o.edges.filter(e => e.relation === 'adopts')) {
      if (!edge.release_scoped && edge.variant_ids?.length !== 1) continue;
      const scope = edge.release_scoped ? '' : edge.variant_ids[0];
      const key = JSON.stringify([edge.release_unit_id, scope]);
      if (!methods.has(key)) methods.set(key, new Set());
      methods.get(key).add(o.concepts.get(edge.concept_id)?.canonical_name);
      if (Object.hasOwn(architectures, edge.concept_id)) {
        if (!architecture.has(key)) architecture.set(key, new Set());
        architecture.get(key).add(architectures[edge.concept_id]);
      }
    }
    const sortedConditions = conditions => JSON.stringify(Object.fromEntries(Object.entries(conditions || {}).sort(([x], [y]) => x.localeCompare(y))));
    for (const x of a.experiments.filter(o.verifiedRow)) {
      if (!['active_params', 'total_params', 'context_length'].includes(x.metric)
          || !Number.isSafeInteger(x.value) || x.value <= 0
          || x.unit !== (x.metric === 'context_length' ? 'tokens' : 'parameters')) continue;
      const scope = sortedConditions(x.conditions);
      const key = JSON.stringify([x.release_unit_id,scope]);
      let bucket = groups.get(key);
      if (!bucket) {
        bucket = { releaseId: x.release_unit_id, scope, counts: new Map() };
        groups.set(key, bucket);
      }
      if (!bucket.counts.has(x.metric)) bucket.counts.set(x.metric, new Map());
      bucket.counts.get(x.metric).set(x.value, x);
    }
    function render(metric) {
      clearCharts(body);
      const data = [];
      const observed = new Set();
      const byType = new Map();
      for (const g of groups.values()) {
        const values = g.counts.get(metric);
        if (values?.size !== 1) continue;
        const x = values.values().next().value;
        const opposite = g.counts.get(metric === 'total_params' ? 'active_params' : 'total_params');
        if (opposite && Array.from(opposite.values()).some(y => y.variant_id === x.variant_id
          && (metric === 'total_params' ? x.value < y.value : x.value > y.value))) continue;
        const unit = o.units.get(g.releaseId);
        const date = unit.first_catalog_date;
        const epoch = dateVal(date);
        if (!Number.isFinite(epoch)) continue;
        const contexts = g.counts.get('context_length');
        const contextRow = contexts?.size === 1 ? contexts.values().next().value : null;
        const context = contextRow && contextRow.variant_id === x.variant_id ? contextRow.value : null;
        const directKey = JSON.stringify([g.releaseId, x.variant_id || '']);
        const methodKey = JSON.stringify([g.releaseId, '']);
        const direct = new Set([...(architecture.get(directKey) || []), ...(architecture.get(methodKey) || [])]);
        // Hybrid residual/attention and routing may coexist. Do not force an exclusive label when the source does not.
        const type = direct.size === 1 ? [...direct][0] : 'Not Disclosed';
        const recipe = [...new Set([...(methods.get(directKey) || []), ...(methods.get(methodKey) || [])])].filter(Boolean).join(', ');
        const name = o.variants.get(x.variant_id)?.name || unit.name;
        const datum = { name, value: [epoch,x.value,context], date, context, type, recipe, scope: g.scope, org: unit.publisher };
        observed.add(g.releaseId);
        data.push(datum);
        if (!byType.has(type)) byType.set(type, []);
        byType.get(type).push(datum);
      }
      item(body, 'p', `ReleaseUnit · N = ${fmt.format(a.units.length)} · ${a.statistics?.methodology?.release_window?.start_month || 'First release'} to ${a.metadata.as_of} · ${ratio(a.units.length - observed.size, a.units.length)} without a verified ${names[metric].toLowerCase()} value in this view.`, 'v22-method');
      item(body, 'p', 'Release dates are catalog dates; month-only entries use the first day for plotting. Different reported parameter scopes are separated. A hollow marker means that no compatible context window is verified.', 'v22-method');
      if (!data.length) { item(body, 'p', 'No verified observations for this metric yet.', 'v22-empty'); return; }
      chart(body, `${names[metric]} by first catalog release date; bubble area signals context window`, 360, {
        legend: { bottom: 0 },
        grid: {left: 63, right: 20, top: 18, bottom: 65},
        tooltip: { renderMode: 'richText', confine: true, formatter: ({data: x}) =>
          `${x.name} · ${x.org}\n${x.date} · ${fmt.format(x.value[1])} parameters\n${x.type}\nContext: ${x.context ? fmt.format(x.context) + ' tokens' : 'Not Disclosed'}\nVerified recipe: ${x.recipe || 'Not Disclosed'}\nReported scope: ${x.scope === '{}' ? 'unspecified' : x.scope}` },
        xAxis: { type: 'time', axisLabel: { hideOverlap: true, formatter: value => new Date(value).toISOString().slice(0, 7) } },
        yAxis: { type: 'log', axisLabel: { formatter: value => compact.format(value) }, splitNumber: 5 },
        series: Array.from(byType, ([name, points]) => ({
          type: 'scatter', name,
          itemStyle: { color: token()?.palette[({ MoE: 0, Dense: 1, Hybrid: 2 })[name]] || token()?.ink.muted },
          symbolSize: value => value[2] ? Math.max(10, Math.min(35, Math.sqrt(value[2]) / 14)) : 12,
          data: points.map(d => ({
            ...d, symbol: ({ MoE: 'circle', Hybrid: 'triangle', Dense: 'rect' })[name] || 'diamond',
            ...(d.context ? {} : {itemStyle: {color: token()?.ink.paperElevated,
              borderColor: token()?.ink.secondary, borderWidth: 1.5}}),
          })),
        })),
      });
      table(body, 'Read source-checked measurements', ['Release', 'Catalog date', names[metric], 'Context', 'Architecture', 'Verified recipe', 'Scope'],
        data.map(d => [d.name, d.date, fmt.format(d.value[1]), d.context ? fmt.format(d.context) : 'Not Disclosed',
          d.type, d.recipe || 'Not Disclosed', d.scope === '{}' ? 'Unspecified' : d.scope]));
    }
    chooser(controls, 'Parameter metric', Object.entries(names), 'total_params', render);
    render('total_params');
  }

  function momentum(root, a, o) {
    const section = item(root, 'section', undefined, 'v22-panel');
    item(section, 'h2', '03 / Adoption momentum');
    const body = item(section, 'div');
    const edgeLinks = o.edges.map(e => ({
      domain: o.concepts.get(e.concept_id)?.domains || [],
      concept: e.concept_id,
      month: o.units.get(e.release_unit_id)?.first_catalog_date?.slice(0, 7),
      unit: e.release_unit_id, stance: e.relation === 'adopts' ? 'adopted_production' : 'ablated_rejected',
    }));
    const last = a.metadata.as_of.slice(0, 7);
    // Compare closed calendar months; the snapshot month may only be partially observed.
    const currentStart = moveMonth(last,-6);
    const priorStart = moveMonth(last,-12);
    const eligible = new Set(a.units.filter(u => u.first_catalog_date.slice(0,7) >= currentStart
      && u.first_catalog_date.slice(0,7) < last).map(u => u.release_unit_id));
    const domainNames = Object.keys(domains);
    const stances = [['adopted_production','Adopted'],['ablated_rejected','Ablated / Rejected']];
    const series = stances.map(([stance,name]) => {
      return { name, type: 'bar', data: domainNames.map(domain => {
        const m = edgeLinks.filter(x => x.stance === stance && x.domain.includes(domain));
        const recent = new Set(m.filter(x => x.month >= currentStart && x.month < last).map(x => x.unit));
        const earlier = new Set(m.filter(x => x.month >= priorStart && x.month < currentStart).map(x => x.unit));
        return { value: recent.size, earlier: earlier.size, delta: recent.size - earlier.size,
          itemStyle: {color: token()?.domains[domain], opacity: stance === 'ablated_rejected' ? 0.38 : 1,
            ...(stance === 'ablated_rejected' ? {borderColor: token()?.stances.ablated_rejected.color,borderWidth: 1, borderType: 'dashed'} : {})} };
      })};
    });
    const covered = new Set(edgeLinks.filter(x => x.month >= currentStart && x.month < last && x.domain.length).map(x => x.unit));
    item(body, 'p', `ReleaseUnit · N = ${fmt.format(eligible.size)} · ${currentStart}–${moveMonth(last,-1)} vs. ${priorStart}–${moveMonth(last,-7)} · ${ratio(eligible.size - covered.size, eligible.size)} without a verified adoption or ablation edge in the recent cohort.`, 'v22-method');
    item(body, 'p', 'Counts compare release cohorts, not first disclosure dates. Each unit counts once per domain and stance; domains overlap. Cited-only and baseline comparisons are not adoption or rejection.', 'v22-method');
    if (!eligible.size) { item(body, 'p', 'No catalog releases in this time window.', 'v22-empty'); return; }
    const previous = series.map(s => ({
      name: `${s.name} (prior)`, type: 'bar',
      data: s.data.map(d => ({ ...d, value: d.earlier,
        itemStyle: { ...d.itemStyle, opacity: d.itemStyle.opacity * .59, borderType: 'dotted',
          borderWidth: 1, borderColor: d.itemStyle.borderColor || d.itemStyle.color } })),
    }));
    const plotted = [...series, ...previous];
    chart(body, 'Verified adoption and ablation by research domain for two six-month catalog cohorts', 315, {
      legend: { bottom: 0 },
      grid: { left: 40, right: 14, top: 20, bottom: 78 },
      xAxis: { type: 'category', data: Object.values(domains), axisLabel: { interval: 0, formatter: name => name === 'Infrastructure' ? 'Infra.' : name, fontSize: 10 } },
      yAxis: { type: 'value', minInterval: 1, min: 0, max: plotted.some(s => s.data.some(x => x.value > 0)) ? undefined : 1 },
      tooltip: { trigger: 'axis', renderMode: 'richText', confine: true,
        formatter: items => items.map(x => `${x.seriesName}: ${x.data.value}`).join('\n') },
      series: plotted,
    });
    table(body, 'Read the stance counts and six-month change', ['Domain','Adopted', 'Change', 'Ablated / Rejected', 'Change'],
      Object.values(domains).map((d,i) => [d, series[0].data[i].value, series[0].data[i].delta, series[1].data[i].value, series[1].data[i].delta]));
    const byConcept = new Map();
    for (const e of edgeLinks) {
      if (e.month < priorStart || e.month >= last || !e.month) continue;
      for (const domain of e.domain) {
        const key = JSON.stringify([domain,e.concept,e.stance]);
        if (!byConcept.has(key)) byConcept.set(key, {domain, concept:e.concept, stance:e.stance, current: new Set(), prior: new Set()});
        byConcept.get(key)[e.month < currentStart ? 'prior' : 'current'].add(e.unit);
      }
    }
    const top = domainNames.flatMap(domain => [...byConcept.values()].filter(r => r.domain === domain)
      .sort((x,y) => (y.current.size + y.prior.size) - (x.current.size + x.prior.size) || x.concept.localeCompare(y.concept)).slice(0,5));
    table(body, 'Read the most observed concepts in the two cohorts', ['Domain', 'Concept', 'Stance', 'Recent units', 'Prior units'],
      top.map(r => [domains[r.domain], o.concepts.get(r.concept).canonical_name, new Map(stances).get(r.stance), r.current.size, r.prior.size]));
  }

  function buildPage(a,o,live) {
    pane.replaceChildren();
    kpis(pane,a,o,live);
    disclosure(pane,a,o);
    scale(pane,a,o);
    momentum(pane,a,o);
  }

  let data;
  function start() {
    if (data) return;
    const mount = pane || home;
    // Legacy matrix.json supplies only its generated catalog audit counter, never legacy pilot claims.
    const catalogUrl = mount.dataset.catalogUrl || (pane ? 'matrix.json' : 'observatory/matrix.json');
    const atlasUrl = mount.dataset.atlasUrl || (pane ? 'atlas/data.json' : 'observatory/atlas/data.json');
    data = Promise.all([loading(atlasUrl), loading(catalogUrl).catch(() => null)]);
    data.then(([atlas, catalog]) => {
      const snapshot = ontology(atlas);
      const live = catalog?.audit?.all?.releases;
      if (pane) buildPage(atlas, snapshot, live);
      if (home) { home.replaceChildren(); kpis(home,atlas,snapshot,live); }
    }).catch(() => {
      for (const m of [pane,home].filter(Boolean)) {
        m.replaceChildren();
        item(m,'p','The verified snapshot is temporarily unavailable.', 'v22-empty');
      }
    });
  }
  if (pane || !globalThis.IntersectionObserver) start();
  else if (home) {
    const observer = new IntersectionObserver(entries => {
      if (entries.some(x => x.isIntersecting)) { observer.disconnect(); start(); }
    }, { rootMargin: '120px' });
    observer.observe(home);
  }
})();
