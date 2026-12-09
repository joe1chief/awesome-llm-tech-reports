// Static, template-driven briefs; the atlas builder imports the JSON templates.
// Phase 3 edge evidence and the legacy checked case ledger have separate scope.
const array = (value) => Array.isArray(value) ? value : [];
const unique = (value) => [...new Set(value)];
const index = (rows, key) => new Map(array(rows).map((row) => [row[key], row]));
const title = (value) => String(value ?? '').replaceAll('_', ' ');
const notDisclosed = 'Not Disclosed';
const relationLabel = {
  adopts: 'Production adoption', rejects_in_ablation: 'Rejected in ablation',
  trained_on: 'Trained on', derived_from: 'Derived from', evaluated_on: 'Evaluated on',
  implements: 'Implements', addresses: 'Addresses'
};

function el(tag, label, className) {
  const node = document.createElement(tag);
  if (label != null) node.textContent = label;
  if (className) node.className = className;
  return node;
}

function panelHeading(parent, label, note) {
  parent.append(el('h4', label));
  if (note) parent.append(el('p', note, 'muted'));
}

function sourceLink(href, label = 'Original document') {
  try {
    const url = new URL(href);
    if (url.protocol === 'https:' && !url.username && !url.password) {
      const link = el('a', label);
      link.href = url.href;
      return link;
    }
  } catch {
    // Missing or malformed URLs remain explicitly unavailable.
  }
  return el('span', notDisclosed, 'muted');
}

function quoteCard(record, doc) {
  const card = el('div', null, 'atlas-evidence');
  card.append(el('blockquote', record.verbatim_quote));
  const locator = [
    array(record.section_path).join(' › '),
    typeof record.page_or_anchor === 'number' ? `Page ${record.page_or_anchor}` : record.page_or_anchor
  ].filter(Boolean).join(' · ');
  card.append(el('p', locator || 'Locator not disclosed', 'muted'));
  card.append(sourceLink(record.source_url ?? doc?.url));
  card.append(el('p', `${record.evidence_id} · Source-checked ${record.human_reviewed ? 'and human-reviewed' : '· no human review recorded'}`, 'muted'));
  return card;
}

function table(container, label, headings, rows) {
  const frame = el('div', null, 'atlas-scroll scroll');
  frame.tabIndex = 0;
  frame.setAttribute('role', 'region');
  frame.setAttribute('aria-label', label);
  const t = el('table');
  t.append(el('caption', label));
  const head = t.createTHead().insertRow();
  for (const h of headings) {
    const th = el('th', h);
    th.scope = 'col';
    head.append(th);
  }
  const body = t.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const td = row.insertCell();
      if (value instanceof Node) td.append(value);
      else td.textContent = value ?? notDisclosed;
    }
  }
  frame.append(t);
  container.append(frame);
}

function caseDetails(caseRow) {
  const detail = el('details');
  detail.append(
    el('summary', caseRow.label),
    el('p', `${caseRow.metric} · ${caseRow.result}`),
    el('p', caseRow.conditions),
    el('p', caseRow.boundary, 'muted')
  );
  for (const anchor of array(caseRow.anchors)) {
    detail.append(el('blockquote', anchor.quote), el('p', `Page ${anchor.page ?? notDisclosed}`, 'muted'));
  }
  detail.append(sourceLink(caseRow.source, 'Pinned publisher report'));
  return detail;
}

function comparisonCharts(root, ledger, caseSet) {
  const observations = array(ledger?.observations).filter((o) => caseSet.has(o.case_id));
  if (!observations.length) return;
  const byId = index(observations, 'id');
  const observationsFor = (comparison) => array(comparison.observations).map((id) => byId.get(id));
  const charts = array(ledger?.comparisons)
    .filter((c) => c.status === 'within_report_contrast')
    .map(observationsFor)
    .filter((series) => series.length > 1 && series.every((o) =>
      o?.kind === 'measurement' && o.source && o.metric === series[0].metric
      && o.source === series[0].source && o.case_id === series[0].case_id
      && o.normalized?.unit && o.normalized.unit === series[0].normalized?.unit
      && Number.isFinite(o.normalized.value) && o.normalized.value >= 0));
  for (const series of charts) {
    const figure = el('figure', null, 'atlas-chart');
    figure.append(el('figcaption', `Within-report contrast · ${title(series[0].metric)}`));
    const max = Math.max(1, ...series.map((o) => o.normalized.value));
    for (const o of series) {
      const value = `${o.normalized.value} ${o.normalized.unit}`;
      const meter = el('meter');
      meter.min = 0;
      meter.max = max;
      meter.value = o.normalized.value;
      meter.setAttribute('aria-label', `${o.label}: ${value}`);
      figure.append(el('p', `${o.label}: ${value}`), meter);
    }
    figure.append(el('p', 'The contrast describes the entire reported configuration, not a causal estimate for an individual mechanism.', 'muted'));
    root.append(figure);
  }
  const blocked = array(ledger?.comparisons).filter((c) =>
    c.status === 'blocked' && observationsFor(c).length > 1 && observationsFor(c).every(Boolean));
  const detail = el('details');
  detail.append(el('summary', 'Observation ledger and comparability decisions'));
  table(detail, 'Measurements, estimates and study sizes (not pooled)', ['Observation', 'Reported value', 'Result type', 'Source'], observations.map((o) => [
    o.label, `${o.value ?? notDisclosed} ${o.unit ?? ''}`, title(o.kind),
    sourceLink(o.source, o.locator?.page ? `Page ${o.locator.page}` : 'Original document')
  ]));
  for (const c of blocked) {
    const labels = observationsFor(c).map((o) => o.label).join(' / ');
    detail.append(el('p', `Not compared: ${labels}. ${array(c.reasons).join('; ')}.`, 'muted'));
  }
  root.append(detail);
}

function coverageTrend(root, edges, periods) {
  // Phase 3 dates may be catalog-month proxies; the chart is descriptive only.
  const months = array(periods);
  if (!months.length) return;
  const bins = months.map((month) => ({
    month,
    N: unique(edges.filter((e) => e.month === month && e.release_unit_id)
      .map((e) => e.release_unit_id)).length
  }));
  const trend = el('figure', null, 'atlas-chart');
  trend.append(el('figcaption', 'Recent evidence coverage by release month'));
  trend.append(el('p', 'Counts distinct ReleaseUnits with matching, checked Layer 2 evidence. Month can be a catalog date proxy; zero bars are not zero industry adoption.', 'muted'));
  if (!bins.some(({ N }) => N > 0)) {
    trend.append(el('p', `${notDisclosed} · No matching dated Layer 2 evidence in this window.`, 'muted'));
  } else {
    const max = Math.max(...bins.map(({ N }) => N));
    for (const { month, N } of bins) {
      const meter = el('meter');
      meter.min = 0;
      meter.max = max;
      meter.value = N;
      meter.setAttribute('aria-label', `${month}: ${N} observed ReleaseUnits`);
      trend.append(el('p', `${month} · ${N} observed`), meter);
    }
  }
  root.append(trend);
}

function sectionEvidence(section, edges, support) {
  if (!edges.length) {
    section.append(el('p', `${notDisclosed} · No matching checked fact in this snapshot. This is not a claim of non-adoption.`, 'muted'));
    return;
  }
  const detail = el('details');
  detail.append(el('summary', 'Phase 3 fact rows and source quotes'));
  const rows = edges.map((edge) => {
    const receipts = el('details');
    receipts.append(el('summary', 'Original evidence'));
    for (const id of edge.evidence_ids) {
      const ev = support.evidence.get(id);
      if (ev) receipts.append(quoteCard(ev, support.documents.get(ev.doc_id)));
    }
    const unit = support.units.get(edge.release_unit_id);
    const scope = edge.release_scoped ? 'Release-scoped' : 'Variant-scoped';
    return [
      unit?.name ?? edge.release_unit_id, edge.org ?? unit?.publisher,
      support.taxonomy.get(edge.concept_id)?.canonical_name ?? title(edge.concept_id),
      relationLabel[edge.relation] ?? title(edge.relation),
      `${scope} · ${edge.observed_usage_stage ? title(edge.observed_usage_stage) : 'Stage not disclosed'}`,
      receipts
    ];
  });
  table(detail, 'Phase 3 checked facts · not a release leaderboard',
    ['Release unit', 'Organization', 'Concept', 'Relationship', 'Scope', 'Quote'], rows);
  section.append(detail);
}

export function briefs(root, data) {
  root.replaceChildren(el('h2', 'Technical Briefs'));
  const templates = array(data.briefTemplates?.topics);
  if (!templates.length) {
    root.append(el('p', `${notDisclosed} · Technical brief templates are unavailable.`, 'muted'));
    return;
  }
  root.append(el('p', 'Structured readings of a bounded evidence corpus. A missing quote is not a finding of non-adoption. Publisher measurements and Phase 3 checked graph facts are shown separately.'));
  const taxonomy = array(data.taxonomy);
  const support = {
    evidence: index(array(data.evidence).filter((e) => e.verified_in_source === true && e.verbatim_quote), 'evidence_id'),
    units: index(data.units, 'release_unit_id'),
    documents: index(data.documents, 'doc_id'),
    taxonomy: index(taxonomy, 'concept_id')
  };
  const edges = array(data.technical_kg?.edges).filter((e) =>
    support.units.has(e.release_unit_id) && array(e.evidence_ids).length
    && e.evidence_ids.every((id) => support.evidence.has(id)));
  const nav = el('ul', null, 'atlas-brief-index');
  for (const t of templates) {
    const li = el('li');
    const a = el('a', t.title);
    a.href = `#brief-${t.id}`;
    a.addEventListener('click', (event) => {
      event.preventDefault();
      const article = document.getElementById(`brief-${t.id}`);
      article?.scrollIntoView({ block: 'start' });
      article?.focus({ preventScroll: true });
    });
    li.append(a);
    nav.append(li);
  }
  root.append(nav);
  for (const template of templates) {
    const article = el('article', null, 'atlas-brief atlas-plate');
    article.id = `brief-${template.id}`;
    article.dataset.briefId = template.id;
    article.tabIndex = -1;
    article.append(el('h3', template.title), el('p', template.question), el('p', template.reading, 'muted'));
    const caseIndex = index(array(data.legacyTopics?.topics).find((t) => t.id === template.legacy_topic)?.cases, 'id');
    const selectedEdges = new Map();
    const selectedCases = new Set();
    for (const slot of array(template.slots)) {
      const section = el('section', null, 'atlas-brief-slot');
      section.dataset.briefSlot = slot.id;
      panelHeading(section, slot.title, slot.reading);
      const ids = new Set(array(slot.concept_ids));
      const groups = new Set(array(slot.problem_groups));
      for (const c of taxonomy) if (groups.has(c.problem_group)) ids.add(c.concept_id);
      const matched = edges.filter((e) => ids.has(e.concept_id));
      for (const e of matched) selectedEdges.set(e.edge_id, e);
      sectionEvidence(section, matched, support);
      const cases = array(slot.case_ids).map((id) => caseIndex.get(id)).filter(Boolean);
      if (cases.length) {
        section.append(el('p', 'Separate evidence · legacy Observatory, publisher cases checked against pinned reports', 'muted'));
        for (const c of cases) {
          selectedCases.add(c.id);
          section.append(caseDetails(c));
        }
      }
      article.append(section);
    }
    const selected = [...selectedEdges.values()];
    const unitLabels = unique(selected.map((e) => e.release_unit_id))
      .map((id) => support.units.get(id)?.name ?? id);
    const models = el('p', unitLabels.length
      ? `Phase 3 ReleaseUnits with checked evidence: ${unitLabels.join(' · ')}.`
      : `Phase 3 ReleaseUnits with checked evidence: ${notDisclosed}.`, 'muted');
    article.append(models);
    coverageTrend(article, selected, data.cooccurrence?.period);
    comparisonCharts(article, data.legacyTopics?.experiments, selectedCases);
    root.append(article);
  }
}
