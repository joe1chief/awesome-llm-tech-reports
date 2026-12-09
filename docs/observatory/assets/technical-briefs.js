// Template-driven briefs. Graph facts, publisher observations and literature signals
// remain separate datasets; sharing a concept does not establish a causal sequence.
const all = (x) => Array.isArray(x) ? x : [];
const unique = (x) => [...new Set(x)];
const idx = (rows, key) => new Map(all(rows).map((r) => [r[key], r]));
const title = (x) => String(x ?? '').replaceAll('_', ' ');
const missing = 'Not Disclosed';
const stanceLabels = {
  adopted_production: 'Adopted', ablated_rejected: 'Ablated / Rejected',
  baseline_compared: 'Baseline / Compared', cited_only: 'Cited Only',
  not_disclosed: missing,
};
const e = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
function styleStance(node, stance) {
  node.dataset.stance = stance;
  const pigment = globalThis.ARCHIVAL_TOKENS?.stances?.[stance];
  if (!pigment) return;
  node.style.backgroundColor = pigment.fill;
  node.style.borderInlineStart = `2px ${pigment.lineStyle} ${pigment.border}`;
  node.style.paddingInline = '.35em';
}
function link(url, label, none = 'No source link in snapshot') {
  try {
    const p = new URL(url);
    if (p.protocol === 'https:' && !p.username && !p.password) {
      return Object.assign(e('a', label), {href: p.href});
    }
  } catch { /* Invalid sources do not become navigation targets. */ }
  return e('span', none, 'atlas-note');
}
function block(parent, heading, note) {
  const section = e('section', null, 'atlas-section atlas-brief-slot');
  section.append(e('h3', heading));
  if (note) section.append(e('p', note, 'atlas-note'));
  parent.append(section);
  return section;
}
function field(parent, name, value) {
  const p = e('p');
  p.append(e('strong', name + ': '), document.createTextNode(value ?? missing));
  parent.append(p);
}
function table(parent, label, headers, rows) {
  const wrap = e('div', null, 'atlas-scroll');
  wrap.tabIndex = 0;
  wrap.setAttribute('role', 'region');
  wrap.setAttribute('aria-label', label);
  const t = e('table');
  t.append(e('caption', label));
  const h = t.createTHead().insertRow();
  for (const heading of headers) {
    const th = e('th', heading);
    th.scope = 'col';
    h.append(th);
  }
  const b = t.createTBody();
  for (const values of rows) {
    const row = b.insertRow();
    for (const value of values) {
      const td = row.insertCell();
      if (value instanceof Node) td.append(value);
      else td.textContent = value ?? missing;
    }
  }
  wrap.append(t);
  parent.append(wrap);
  return wrap;
}
function quotes(ids, support) {
  const detail = e('details');
  detail.append(e('summary', 'Check the source'));
  for (const id of unique(ids)) {
    const q = support.evidence.get(id);
    if (!q) continue;
    const div = e('div', null, 'atlas-evidence');
    div.append(e('blockquote', q.verbatim_quote));
    const page = q.page_or_anchor;
    const locator = [all(q.section_path).join(' › '), typeof page === 'number' ? `Page ${page}` : page].filter(Boolean);
    div.append(e('p', locator.join(' · ') || 'No locator in snapshot', 'atlas-note'),
      link(q.source_url ?? support.documents.get(q.doc_id)?.url, 'Original document'));
    detail.append(div);
  }
  return detail;
}
function scope(data) {
  const w = data.statistics?.methodology?.release_window;
  return w?.start_month && w?.end_date ? `${w.start_month} to ${w.end_date}` : (data.metadata?.as_of ?? 'undated snapshot');
}
function kpis(parent, counts) {
  const list = e('dl', null, 'atlas-counts');
  for (const [label, value] of counts) {
    const item = e('div');
    item.append(e('dt', label), e('dd', value));
    list.append(item);
  }
  parent.append(list);
}
function chart(parent, name, option) {
  if (!globalThis.echarts || !globalThis.ARCHIVAL_TOKENS) return;
  const node = e('div', null, 'v22-chart');
  node.style.minHeight = '300px';
  node.setAttribute('role', 'img');
  node.setAttribute('aria-label', name);
  parent.append(node);
  const instance = echarts.init(node, 'archival-observatory', {renderer: 'svg'});
  const update = () => {
    if (!node.isConnected) {
      watcher?.disconnect();
      instance.dispose();
      return;
    }
    instance.resize();
  };
  const watcher = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(update) : null;
  watcher?.observe(node);
  instance.setOption({animation: false, aria: {enabled: true}, ...option});
  return () => { watcher?.disconnect(); instance.dispose(); node.remove(); };
}
function discoveryModel(data) {
  const evidence = idx(all(data.evidence).filter((r) => r.verified_in_source === true && r.verbatim_quote?.trim()), 'evidence_id');
  const support = {
    evidence, units: idx(data.units, 'release_unit_id'), variants: idx(data.variants, 'variant_id'),
    documents: idx(data.documents, 'doc_id'), concepts: idx(data.taxonomy, 'concept_id'),
  };
  const grounded = (r) => support.units.has(r.release_unit_id) && all(r.evidence_ids).length > 0 &&
    r.evidence_ids.every((id) => evidence.has(id));
  return {...support, grounded};
}
function forTopic(template, data, legacy, support) {
  const slots = all(template.slots).map((slot) => ({
    ...slot,
    ids: new Set([...all(slot.concept_ids), ...all(data.taxonomy)
      .filter((c) => all(slot.problem_groups).includes(c.problem_group)).map((c) => c.concept_id)])
  }));
  const ids = new Set(slots.flatMap((slot) => [...slot.ids]));
  const cases = all(all(legacy?.topics).find((t) => t.id === template.legacy_topic)?.cases);
  const includedCases = new Set(slots.flatMap((slot) => all(slot.case_ids)));
  const caseRows = cases.filter((row) => includedCases.has(row.id));
  return {slots, ids, cases: caseRows, caseIndex: idx(caseRows, 'id'),
    observations: all(legacy?.experiments?.observations).filter((r) => includedCases.has(r.case_id)),
    facts: all(data.facts).filter((r) => ids.has(r.concept_id) && support.grounded(r)),
    edges: all(data.technical_kg?.edges).filter((r) => ids.has(r.concept_id) && support.grounded(r)),
  };
}
function matrix(article, model, data, support) {
  const facts = model.facts.filter((r) => r.stance in stanceLabels);
  const supported = new Set(facts.map((r) => r.release_unit_id));
  const publicUnits = all(data.units);
  const section = block(article, '01 / Design Space Matrix',
    `Unit: ReleaseUnit or publisher roll-up · eligible ReleaseUnits N=${publicUnits.length} · ${scope(data)} · ${publicUnits.length - supported.size} lack a matching checked fact. Not Disclosed means missing evidence, not non-adoption.`);
  const nonEmpty = model.slots.filter((s) => s.ids.size);
  if (!nonEmpty.length) {
    section.append(e('p', 'No eligible concept routes in this snapshot.', 'atlas-note'));
    return;
  }
  const tools = e('div', null, 'atlas-controls');
  const group = e('select');
  group.setAttribute('aria-label', 'Design space grouping');
  group.append(new Option('By ReleaseUnit', 'unit'), new Option('By organization (publisher label)', 'org'));
  const query = e('input');
  query.type = 'search'; query.placeholder = 'Find a release or publisher';
  query.setAttribute('aria-label', query.placeholder);
  const restored = e('label');
  const include = e('input');
  include.type = 'checkbox';
  restored.append(include, document.createTextNode(' Include units without checked facts'));
  tools.append(group, query, restored);
  const output = e('div');
  section.append(tools, output);
  const draw = () => {
    const q = query.value.toLocaleLowerCase().trim();
    const groups = new Map();
    for (const u of publicUnits) {
      if (!include.checked && !supported.has(u.release_unit_id)) continue;
      if (!`${u.publisher} ${u.name} ${u.release_unit_id}`.toLocaleLowerCase().includes(q)) continue;
      const byOrg = group.value === 'org';
      const key = byOrg ? (u.publisher ?? missing) : u.release_unit_id;
      const label = byOrg ? key : `${u.publisher ?? missing} / ${u.name}`;
      if (!groups.has(key)) groups.set(key, {label, ids: new Set()});
      groups.get(key).ids.add(u.release_unit_id);
    }
    output.replaceChildren();
    if (!groups.size) {
      output.append(e('p', 'No matching ReleaseUnits. Change the search or include units without checked facts.', 'atlas-note'));
      return;
    }
    const rows = [...groups.values()].sort((a, b) => a.label.localeCompare(b.label)).map(({label, ids}) => [
      label, ...nonEmpty.map((slot) => {
        const matches = facts.filter((r) => ids.has(r.release_unit_id) && slot.ids.has(r.concept_id));
        if (!matches.length) {
          const badge = e('span', missing, 'atlas-note');
          styleStance(badge, 'not_disclosed');
          return badge;
        }
        const details = e('details');
        const summary = e('summary', unique(matches.map((r) => stanceLabels[r.stance])).join(' · '));
        const distinct = unique(matches.map((r) => r.stance));
        if (distinct.length === 1) styleStance(summary, distinct[0]);
        details.append(summary);
        for (const fact of matches) {
          const name = support.concepts.get(fact.concept_id)?.canonical_name ?? title(fact.concept_id);
          const unit = support.units.get(fact.release_unit_id)?.name ?? fact.release_unit_id;
          const variant = support.variants.get(fact.variant_id)?.name ?? fact.variant_id;
          details.append(e('p', `${name} · ${stanceLabels[fact.stance]} · ${variant ? `Variant: ${variant}` : unit}`),
            quotes(fact.evidence_ids, support));
        }
        return details;
      })
    ]);
    table(output, 'Checked stances by design route', [group.value === 'org' ? 'Organization' : 'ReleaseUnit',
      ...nonEmpty.map((s) => s.title)], rows);
  };
  group.addEventListener('change', draw);
  include.addEventListener('change', draw);
  query.addEventListener('input', draw);
  draw();
}
function trend(article, model, data) {
  const dates = unique(all(data.statistics?.adoption_trends?.monthly).map((r) => r.period).filter(Boolean)).sort();
  const rows = dates.map((date) => {
    const cohort = new Set(all(data.units).filter((r) => r.first_catalog_date?.slice(0, 7) === date).map((r) => r.release_unit_id));
    const applicable = model.edges.filter((r) => cohort.has(r.release_unit_id));
    const adopted = unique(applicable.filter((r) => r.relation === 'adopts' && r.stance === 'adopted_production').map((r) => r.release_unit_id));
    const rejected = unique(applicable.filter((r) => r.relation === 'rejects_in_ablation' && r.stance === 'ablated_rejected').map((r) => r.release_unit_id));
    return {date, N: cohort.size, adopted: adopted.length, rejected: rejected.length,
      unknown: cohort.size - unique([...adopted, ...rejected]).length};
  });
  const section = block(article, '02 / Observed adoption and ablation',
    `ReleaseUnit by first catalog month · ${scope(data)}. Observed categories can overlap. Checking one route is not full recipe disclosure. Missing coverage is not absence of adoption.`);
  if (!rows.some((r) => r.adopted + r.rejected)) section.append(e('p', 'No matching dated verified Layer 2 records in the available window.', 'atlas-note'));
  else {
    const tok = globalThis.ARCHIVAL_TOKENS;
    const palette = ['adopted_production', 'ablated_rejected', 'not_disclosed'].map((stance) => tok?.stances?.[stance]?.color);
    chart(section, 'Observed ReleaseUnit counts by first catalog month', {
      grid: {containLabel: true, left: 8, right: 10, bottom: 40},
      legend: {bottom: 0}, tooltip: {trigger: 'axis', confine: true},
      xAxis: {type: 'category', data: rows.map((r) => r.date), axisLabel: {hideOverlap: true}},
      yAxis: {type: 'value', minInterval: 1, name: 'ReleaseUnits'},
      series: [
        ['Adopted', 'adopted'], ['Ablated / Rejected', 'rejected'], ['Not Disclosed', 'unknown']
      ].map(([name, key], i) => ({name, type: 'bar', data: rows.map((r) => r[key]), itemStyle: {color: palette[i]}})),
    });
  }
  if (rows.length) {
    const detail = e('details');
    detail.append(e('summary', 'Show monthly counts, denominator and missing rate'));
    table(detail, 'ReleaseUnit counts by first catalog month',
      ['Month', 'N', 'Adopted', 'Ablated / Rejected', 'Not Disclosed'], rows.map((r) =>
        [r.date, r.N, r.adopted, r.rejected, r.N ? `${r.unknown} / ${r.N} (${(100*r.unknown/r.N).toFixed(1)}%)` : 'N/A']));
    section.append(detail);
  }
}
function transition(article, model, data, signal, support) {
  const section = block(article, '03 / Research-to-serving stage ledger',
    `Observed stage chains only · core snapshot ${data.metadata?.as_of ?? 'undated'} · signal snapshot ${signal?.as_of ?? 'unavailable'}. Paper matches and release-note mentions are leads, not adoption or causal milestones. Dates are not the first use in the field.`);
  const concepts = [...model.ids].map((id) => support.concepts.get(id)).filter(Boolean).sort((a,b) => a.canonical_name.localeCompare(b.canonical_name));
  if (!concepts.length) {
    section.append(e('p', 'No eligible concepts to place.', 'atlas-note'));
    return;
  }
  const picker = e('select');
  picker.setAttribute('aria-label', 'Concept transition ledger');
  for (const c of concepts) picker.append(new Option(c.canonical_name, c.concept_id));
  const initial = concepts.find((c) => {
    const row = signal?.concepts?.[c.concept_id];
    return row?.canonical_name === c.canonical_name &&
      all(row.events).some((r) => r.stage === 'academic' && r.date_basis === 'arXiv v1 publication');
  });
  if (initial) picker.value = initial.concept_id;
  const visual = e('div');
  const details = e('div');
  section.append(picker, visual, details);
  let dispose;
  const render = () => {
    const id = picker.value, c = support.concepts.get(id);
    const tc = signal?.concepts?.[id];
    // Stable ID and exact canonical label required across independently bound snapshots.
    const safe = tc?.canonical_name === c?.canonical_name ? all(tc.events) : [];
    const papers = safe.filter((r) => r.stage === 'academic' && r.date_basis === 'arXiv v1 publication');
    const facts = model.edges.filter((r) => r.concept_id === id);
    const designs = model.facts.filter((r) => r.concept_id === id &&
      ['baseline_compared', 'cited_only', 'ablated_rejected'].includes(r.stance));
    const layer2 = (r) => {
      const item = e('div');
      const u = support.units.get(r.release_unit_id);
      item.append(e('p', `${u?.name ?? r.release_unit_id}${r.observed_on ? ` · ${r.observed_on}${r.date_proxy ? ' (catalog proxy)' : ''}` : ''}`),
        quotes(r.evidence_ids, support));
      return item;
    };
    const papersNode = e('div');
    for (const p of papers) {
      const line = e('p');
      line.append(document.createTextNode(`${p.date ?? 'Undated'} · `), link(p.source_url, p.label));
      papersNode.append(line);
    }
    const toGroup = (rs) => {
      if (!rs.length) return missing;
      const item = e('div');
      for (const r of rs) item.append(layer2(r));
      return item;
    };
    const flagship = facts.filter((r) => r.relation === 'adopts' && r.stance === 'adopted_production' && r.flagship && r.release_scoped);
    const serving = facts.filter((r) => r.relation === 'implements');
    const lanes = ['Lab', 'Report', 'Flagship', 'Serving'];
    // Do not assign day precision to a month-only publication date.
    const points = [papers, designs, flagship, serving].map((rows, lane) => rows
      .map((r) => ({date: r.date_proxy ? null : r.date ?? r.observed_on, label: r.label ?? support.units.get(r.release_unit_id)?.name}))
      .filter((r) => /^\d{4}-\d{2}-\d{2}$/.test(r.date ?? '')).map((r) => [r.date, lane]));
    const n = points.reduce((sum, p) => sum + p.length, 0);
    const flat = points.flat().map(([date]) => date).sort();
    dispose?.();
    visual.replaceChildren(e('p', n
      ? `Dated source-event markers N=${n} · ${flat[0]} to ${flat.at(-1)} · ${points.filter((p) => !p.length).length}/4 lanes lack eligible dated milestones.`
      : 'No source-dated milestones for this concept. Undated or catalog-proxy evidence is still reachable in the ledger.', 'atlas-note'));
    const ink = globalThis.ARCHIVAL_TOKENS?.domains;
    if (n) dispose = chart(visual, 'Four evidence stages over time', {
      grid: {containLabel: true, left: 6, right: 22, bottom: 20},
      tooltip: {trigger: 'item', confine: true},
      xAxis: {type: 'time', axisLabel: {hideOverlap: true}},
      yAxis: {type: 'category', data: lanes},
      series: points.map((p, lane) => ({name: lanes[lane], type: 'scatter', data: p, symbolSize: 10,
        itemStyle: {color: [ink?.data, ink?.evaluation, ink?.algorithm, ink?.infrastructure][lane]}})),
    });
    details.replaceChildren();
    table(details, `${c?.canonical_name ?? id} · evidence-bearing stages`, ['Stage', 'Observation'], [
      ['01 / Lab literature', papers.length ? papersNode : missing],
      ['02 / Report cites, compares, or ablates', toGroup(designs)],
      ['03 / Flagship adoption', toGroup(flagship)],
      ['04 / Verified serving support', toGroup(serving)],
    ]);
    const mentions = safe.filter((r) => r.stage === 'infra');
    if (mentions.length) {
      const notes = e('details');
      notes.append(e('summary', 'Release-note leads (not verified implementation)'));
      for (const p of mentions) {
        const line = e('p');
        line.append(document.createTextNode(`${p.date ?? 'Undated'} · `), link(p.source_url, p.label));
        notes.append(line);
      }
      details.append(notes);
    }
  };
  picker.addEventListener('change', render);
  render();
}
function benchmarkCoverage(article, model, support, data) {
  const seen = model.observations.filter((r) => r.conditions?.benchmark);
  if (!seen.length) return;
  const section = block(article, 'Evaluation protocol coverage',
    `Sampling unit: selected publisher observations; N=${model.observations.length} · ${seen.length} disclose a benchmark · ${scope(data)}. Cells count scoped observation records, not distinct evaluations, rankings, or model adoption. Dash means not represented in this ledger.`);
  const publisher = (r) => support.variants.get(model.caseIndex.get(r.case_id)?.catalog_id)?.publisher ?? missing;
  const orgs = unique(seen.map(publisher)).sort();
  const protocols = unique(seen.map((r) => [r.conditions.benchmark,
    r.conditions.protocol ?? r.conditions.harness ?? r.conditions.score_source ?? missing].join(' / '))).sort();
  const key = (r) => [r.conditions.benchmark,
    r.conditions.protocol ?? r.conditions.harness ?? r.conditions.score_source ?? missing].join(' / ');
  const records = orgs.flatMap((org, y) => protocols.map((protocol, x) =>
    [x, y, seen.filter((r) => publisher(r) === org && key(r) === protocol).length]));
  const tok = globalThis.ARCHIVAL_TOKENS;
  chart(section, 'Publisher observation counts by evaluation protocol', {
    grid: {containLabel: true, left: 12, right: 10, bottom: 15},
    tooltip: {confine: true},
    xAxis: {type: 'category', data: protocols.map((_, i) => `P${i + 1}`)},
    yAxis: {type: 'category', data: orgs, axisLabel: {width: 78, overflow: 'truncate'}},
    visualMap: {show: false, min: 0, max: Math.max(1, ...records.map((r) => r[2])),
      inRange: {color: [tok?.ink?.paperInset, tok?.domains?.evaluation]}},
    series: [{type: 'heatmap', data: records}],
  });
  const detail = e('details');
  detail.append(e('summary', 'Protocol key and source counts'));
  table(detail, 'Benchmark and protocol observation ledger',
    ['Publisher', ...protocols], orgs.map((org, y) =>
      [org, ...protocols.map((_, x) => records.find((r) => r[0] === x && r[1] === y)?.[2] || '—')]));
  section.append(detail);
}
function ledger(article, model, legacy, data, support) {
  const observations = model.observations;
  const section = block(article, '04 / Experiment & Ablation Ledger',
    `N=${observations.length} scoped publisher observations · ${scope(data)}. ${legacy?.comparison_policy ?? 'Do not pool results with different units, protocols, or conditions.'}`);
  const controls = e('div', null, 'atlas-controls');
  const search = e('input');
  search.type = 'search';
  search.placeholder = 'Filter by observation, metric, or condition';
  search.setAttribute('aria-label', search.placeholder);
  const sort = e('select');
  sort.setAttribute('aria-label', 'Sort observation ledger');
  sort.append(new Option('Source order', 'none'), new Option('By metric', 'metric'), new Option('By result type', 'kind'));
  controls.append(search, sort);
  const results = e('div');
  section.append(controls, results);
  const draw = () => {
    const query = search.value.toLocaleLowerCase().trim();
    const rows = observations.filter((r) => `${r.label} ${r.metric} ${r.kind} ${JSON.stringify(r.conditions)} ${model.caseIndex.get(r.case_id)?.label ?? ''}`
      .toLocaleLowerCase().includes(query));
    if (sort.value !== 'none') rows.sort((a,b) => String(a[sort.value] ?? '').localeCompare(String(b[sort.value] ?? '')));
    results.replaceChildren();
    if (!rows.length) {
      results.append(e('p', 'No matching observations.', 'atlas-note'));
      return;
    }
    table(results, 'Publisher measurements, estimates and study sizes (not pooled)', ['Observation', 'Metric and reported result', 'Check the source'], rows.map((r) => {
      const c = model.caseIndex.get(r.case_id);
      const source = e('details');
      source.append(e('summary', 'Check the source'));
      const conditionPairs = Object.entries(r.conditions ?? {}).map(([k, v]) => `${title(k)}: ${v ?? missing}`);
      const conditions = [c?.conditions, ...conditionPairs].filter(Boolean);
      field(source, 'Conditions', conditions.join(' · ') || missing);
      field(source, 'Comparison limit', c?.boundary);
      if (r.locator?.quote) source.append(e('blockquote', r.locator.quote));
      if (r.locator?.page != null) source.append(e('p', `Page ${r.locator.page}`, 'atlas-note'));
      for (const a of all(c?.anchors)) {
        source.append(e('blockquote', a.quote), e('p', a.page != null ? `Page ${a.page}` : 'No page locator', 'atlas-note'));
      }
      source.append(link(r.source ?? c?.source, 'Pinned publisher report'));
      return [`${c?.label ?? r.case_id} · ${r.label}`, `${title(r.metric)} · ${r.value ?? missing} ${r.unit ?? ''} · ${title(r.kind)}`, source];
    }));
  };
  sort.addEventListener('change', draw);
  search.addEventListener('input', draw);
  draw();
  const decisions = e('details');
  decisions.append(e('summary', 'Comparability decisions'));
  const byId = idx(observations, 'id');
  for (const record of all(legacy?.experiments?.comparisons)) {
    const matched = all(record.observations).map((id) => byId.get(id));
    if (matched.length < 2 || matched.some((r) => !r)) continue;
    const names = matched.map((r) => r.label).join(' / ');
    field(decisions, names, [title(record.status), ...all(record.reasons)].join(' · '));
  }
  if (decisions.children.length > 1) section.append(decisions);
  const checked = all(data.experiments).filter((r) =>
    model.facts.some((f) => f.release_unit_id === r.release_unit_id && all(f.evidence_ids).some((id) => all(r.evidence_ids).includes(id))) &&
    support.grounded(r));
  if (checked.length) table(section, 'Separate Atlas experiments with direct evidence join', ['ReleaseUnit', 'Measurement', 'Source'],
    checked.map((r) => [support.units.get(r.release_unit_id)?.name, `${title(r.metric)} · ${r.value} ${r.unit}`,
      quotes(r.evidence_ids, support)]));
}
function gaps(article, model, data, support) {
  const leads = all(data.gap_diagnostics?.gaps).filter((g) => all(g.concept_ids).some((id) => model.ids.has(id)) &&
    all(g.evidence_ids).length && g.evidence_ids.every((id) => support.evidence.has(id)));
  const keys = new Set(leads.map((g) => g.gap_id));
  const questions = all(data.hypotheses?.hypotheses).filter((h) => keys.has(h.gap_id));
  const section = block(article, '05 / Open gaps & research questions',
    `Atlas snapshot ${data.metadata?.as_of ?? 'undated'} · ${leads.length} matching leads · ${questions.length} matching candidate questions. A gap is not proof of absence and novelty labels are not systematic reviews.`);
  if (!leads.length) section.append(e('p', 'No evidence-bound leads or candidates match this topic in the current snapshot.', 'atlas-note'));
  for (const r of leads) {
    const d = e('details');
    d.append(e('summary', `${title(r.detector)} · ${all(r.concept_ids).map((id) => support.concepts.get(id)?.canonical_name ?? title(id)).join(' / ')}`),
      e('p', r.reason), quotes(r.evidence_ids, support));
    for (const h of questions.filter((candidate) => candidate.gap_id === r.gap_id)) {
      const panel = e('section', null, 'atlas-evidence');
      panel.append(e('h4', h.research_question));
      field(panel, 'Literature screening', title(h.novelty_status ?? 'not screened'));
      field(panel, 'Minimum viable experiment', h.mve?.intervention);
      field(panel, 'Falsification criterion', h.mve?.falsification_criterion);
      field(panel, 'Baseline', h.mve?.baseline);
      if (all(h.mve?.metrics).length) field(panel, 'Metrics', h.mve.metrics.join(' · '));
      for (const paper of all(h.literature?.papers)) {
        const p = e('p');
        p.append(link(paper.url ?? all(paper.links)[0], paper.title));
        panel.append(p);
      }
      d.append(panel);
    }
    section.append(d);
  }
}
function render(root, data, legacy, signal) {
  const templates = all(data.briefTemplates?.topics);
  const support = discoveryModel(data);
  root.replaceChildren();
  const intro = e('header', null, 'atlas-section');
  intro.append(e('h1', 'Technical Briefs'),
    e('p', 'Design choices, measurements and open research questions, read against their original evidence. Missing quotes never imply non-adoption.'));
  const nav = e('ul', null, 'atlas-brief-index');
  for (const t of templates) {
    const li = e('li');
    li.append(Object.assign(e('a', t.title), {href: `#brief-${t.id}`}));
    nav.append(li);
  }
  intro.append(nav); root.append(intro);
  if (!templates.length) root.append(e('p', 'No checked technical brief templates in this snapshot.', 'atlas-note'));
  for (const t of templates) {
    const model = forTopic(t, data, legacy, support);
    const article = e('article', null, 'atlas-plate atlas-brief');
    article.id = `brief-${t.id}`; article.dataset.briefId = t.id;
    article.append(e('h2', t.title), e('p', t.question), e('p', t.reading, 'atlas-note'));
    const checked = new Set(model.facts.map((r) => r.release_unit_id));
    kpis(article, [
      ['Eligible ReleaseUnits', support.units.size],
      ['ReleaseUnits with matching checked facts', checked.size],
      ['Verified topic quotes', unique(model.facts.flatMap((r) => r.evidence_ids)).length],
      ['Scoped publisher observations', model.observations.length],
    ]);
    article.append(e('p', `ReleaseUnit window: ${scope(data)} · missing coverage: ${support.units.size ? (100*(support.units.size-checked.size)/support.units.size).toFixed(1) + '%' : 'N/A'} · verified snapshot ${data.metadata?.as_of ?? 'undated'}. Publisher observations have a separate sample.`, 'atlas-note'));
    const glossary = e('details');
    glossary.append(e('summary', 'How to read each technology route'));
    for (const s of model.slots) field(glossary, s.title, s.reading);
    article.append(glossary);
    // Connect before computing ECharts SVG sizes.
    root.append(article);
    matrix(article, model, data, support);
    trend(article, model, data);
    transition(article, model, data, signal, support);
    benchmarkCoverage(article, model, support, data);
    ledger(article, model, legacy, data, support);
    gaps(article, model, data, support);
  }
}
const root = document.getElementById('observatory-briefs');
async function asset(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error('Briefs asset could not be loaded');
  return r.json();
}
if (root) {
  Promise.all([
    asset('./atlas/data.json'),
    asset('./topics.json').catch(() => null),
    asset('./atlas/signals/concept_trajectories.json').catch(() => null),
  ]).then(([data, legacy, signals]) => render(root, data, legacy, signals)).catch(() => {
    // Preserve existing static hand-checked cases if the common payload is unavailable.
    root.prepend(e('p', 'Verified Atlas data is unavailable. The expanded technical brief views could not be loaded.', 'atlas-note'));
  });
}
