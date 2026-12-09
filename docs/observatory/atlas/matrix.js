const domains = ['data', 'algorithm', 'infrastructure', 'evaluation'];
const tierLabels = {
  tier_1_full_report: 'Tier 1 · Full report',
  tier_2_system_card_or_blog: 'Tier 2 · System card or technical blog',
  tier_3_model_card: 'Tier 3 · Model card',
  tier_4_stub_or_empty: 'Tier 4 · Stub or missing document',
};
const relationLabels = {
  adopts: 'Documented adoption', rejects_in_ablation: 'Rejected in ablation',
  trained_on: 'Trained on', evaluated_on: 'Evaluated on', derived_from: 'Derived from',
  implements: 'Implements', addresses: 'Addresses',
};
const stanceLabels = {
  adopted_production: 'Documented adoption', ablated_rejected: 'Rejected in ablation',
  baseline_compared: 'Comparison baseline', cited_only: 'Cited only',
  not_disclosed: 'Explicitly not disclosed',
};
const count = new Intl.NumberFormat('en-US');
const fraction = new Intl.NumberFormat('en-US', {style: 'percent', maximumFractionDigits: 1});
const notDisclosed = 'Not Disclosed in this snapshot';
const humanize = (value) => String(value ?? '').replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase());
const byText = (a, b) => String(a).localeCompare(String(b), 'en');
const records = (value) => (Array.isArray(value) ? value : []);
const keyed = (values, key) => new Map(records(values).map((x) => [x[key], x]));

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function safeLink(value, label, anchor) {
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password) return null;
    if (!url.hash && typeof anchor === 'number') url.hash = `page=${anchor}`;
    if (!url.hash && typeof anchor === 'string' && anchor) url.hash = anchor;
    const link = el('a', label);
    link.href = url.href;
    return link;
  } catch {
    return null;
  }
}

function table(parent, caption, columns) {
  const scroller = el('div', null, 'atlas-scroll');
  scroller.tabIndex = 0;
  scroller.setAttribute('role', 'region');
  scroller.setAttribute('aria-label', caption);
  const t = el('table', null, 'atlas-table');
  const cap = el('caption', caption);
  const head = el('thead');
  const tr = el('tr');
  for (const title of columns) {
    const th = el('th', title);
    th.scope = 'col';
    tr.append(th);
  }
  const body = el('tbody');
  head.append(tr);
  t.append(cap, head, body);
  scroller.append(t);
  parent.append(scroller);
  return body;
}

function row(body, label) {
  const tr = el('tr');
  const th = el('th', label);
  th.scope = 'row';
  tr.append(th);
  body.append(tr);
  return tr;
}

function select(control, label, options, value) {
  const wrapper = el('label', null, 'atlas-field');
  const input = el('select');
  input.setAttribute('aria-label', label);
  wrapper.append(el('span', label), input);
  for (const [key, display] of options) {
    const option = el('option', display);
    option.value = key;
    input.append(option);
  }
  input.value = value ?? options[0]?.[0] ?? '';
  control.append(wrapper);
  return input;
}

function catalog(data) {
  const taxonomy = keyed(data.taxonomy, 'concept_id');
  // Every displayed fact, edge, or numeric comparison must resolve to source-checked evidence.
  const evidence = keyed(records(data.evidence).filter((e) =>
    e.verified_in_source === true && typeof e.verbatim_quote === 'string' && e.verbatim_quote.trim()), 'evidence_id');
  const verified = (r) => records(r.evidence_ids).length > 0 &&
    r.evidence_ids.every((id) => evidence.has(id));
  const units = keyed(data.units, 'release_unit_id');
  return {
    taxonomy, evidence, units,
    names: (id) => taxonomy.get(id)?.canonical_name ?? humanize(id),
    variants: keyed(data.variants, 'variant_id'),
    documents: keyed(data.documents, 'doc_id'),
    edges: records(data.technical_kg?.edges).filter((x) => units.has(x.release_unit_id) && verified(x)),
    facts: records(data.facts).filter((x) => units.has(x.release_unit_id) && verified(x)),
    experiments: records(data.experiments).filter((x) => units.has(x.release_unit_id) && verified(x) &&
      typeof x.value === 'number' && Number.isFinite(x.value)),
  };
}

function variantLabel(ctx, id) {
  return ctx.variants.get(id)?.name ?? id;
}

function scope(ctx, r) {
  const ids = r.variant_id ? [r.variant_id] : records(r.variant_ids);
  if (ids.length) return `Variant scope: ${ids.map((id) => variantLabel(ctx, id)).join(', ')}`;
  return r.release_scoped === true ? 'Release-level disclosure; not a claim about every variant' : 'No variant stated';
}

function recordLabel(ctx, r) {
  if (r.relation) {
    const target = r.concept_id ?? r.target;
    return `${relationLabels[r.relation] ?? humanize(r.relation)}: ${ctx.names(target)}`;
  }
  if (r.metric) return `${humanize(r.metric)}: ${count.format(r.value)} ${r.unit ?? ''}`.trim();
  return `${stanceLabels[r.stance] ?? humanize(r.stance)}: ${ctx.names(r.concept_id)}`;
}

function evidencePanel(root, ctx) {
  const dialog = el('dialog', null, 'atlas-evidence-dialog');
  const title = el('h3');
  title.id = `${root.id || 'atlas'}-source-dialog-title`;
  dialog.setAttribute('aria-labelledby', title.id);
  const close = el('button', 'Close evidence');
  close.type = 'button';
  close.autofocus = true;
  close.addEventListener('click', () => dialog.close());
  const content = el('div');
  dialog.append(title, close, content);
  root.append(dialog);
  return (item, trigger) => {
    title.textContent = recordLabel(ctx, item);
    const qualifiers = [scope(ctx, item), item.observed_usage_stage && `Documented stage: ${humanize(item.observed_usage_stage)}`];
    for (const [k, value] of Object.entries(item.conditions ?? {})) {
      const printable = typeof value === 'object' ? JSON.stringify(value) : value;
      qualifiers.push(`${humanize(k)}: ${printable}`);
    }
    content.replaceChildren(el('p', qualifiers.filter(Boolean).join(' · '), 'atlas-note'));
    for (const id of new Set(item.evidence_ids)) {
      const ev = ctx.evidence.get(id);
      if (!ev) continue;
      const source = el('section', null, 'atlas-quote');
      const locator = [
        records(ev.section_path).filter((p) => typeof p === 'string').join(' › '),
        typeof ev.page_or_anchor === 'number' ? `Page ${ev.page_or_anchor}` : ev.page_or_anchor,
      ].filter(Boolean).join(' · ');
      const status = ev.human_reviewed ? 'Source checked; human-reviewed' : 'Source checked; not human-reviewed';
      source.append(el('blockquote', ev.verbatim_quote), el('p', [locator, status].filter(Boolean).join(' · '), 'atlas-note'));
      const link = safeLink(ev.source_url ?? ctx.documents.get(ev.doc_id)?.url, 'Open source document', ev.page_or_anchor);
      if (link) source.append(link);
      content.append(source);
    }
    dialog.addEventListener('close', () => trigger.focus(), {once: true});
    dialog.showModal();
  };
}

function citedList(items, ctx, open) {
  if (!items.length) return el('span', notDisclosed, 'atlas-note');
  const list = el('ul', null, 'atlas-evidence-list');
  for (const item of items) {
    const li = el('li');
    const trigger = el('button', recordLabel(ctx, item), 'atlas-cite');
    trigger.type = 'button';
    trigger.addEventListener('click', () => open(item, trigger));
    li.append(trigger);
    if (item.variant_ids?.length || item.variant_id) li.append(el('small', scope(ctx, item), 'atlas-note'));
    list.append(li);
  }
  return list;
}

async function institutionDisplay() {
  try {
    const response = await fetch(new URL('./institution-display.json', import.meta.url));
    if (response.ok) return new Map(Object.entries((await response.json()).publishers ?? {}));
  } catch { /* keep the factual publisher spelling when the display registry is unavailable */ }
  return new Map();
}

export function combineDisclosure(rows, labels) {
  const cells = new Map();
  for (const source of records(rows)) {
    const entry = labels.get(source.organization);
    const organization = entry?.publisher ?? source.organization;
    const id = JSON.stringify([entry?.institution_id ?? organization, source.disclosure_tier, source.domain]);
    if (!cells.has(id)) cells.set(id, {...source, organization, N: 0, observed: 0, unknown: 0, not_applicable: 0});
    const cell = cells.get(id);
    for (const key of ['N', 'observed', 'unknown', 'not_applicable']) cell[key] += source[key];
  }
  return [...cells.values()];
}

function disclosure(parent, statistics, labels) {
  const source = combineDisclosure(statistics?.disclosure_matrix, labels);
  parent.append(el('h3', 'Disclosure completeness'));
  const explanation = el('p', 'Cells show source-checked concept coverage, not adoption. “Not Disclosed in this snapshot” also includes unprocessed or unverified sources. Only an explicit ablation can show rejection.', 'atlas-note');
  parent.append(explanation);
  if (!source.length) {
    parent.append(el('p', 'No disclosure matrix in this snapshot.', 'atlas-note'));
    return;
  }
  const controls = el('div', null, 'atlas-controls');
  const orgs = [...new Set(source.map((d) => d.organization))].sort(byText);
  const tiers = [...new Set(source.map((d) => d.disclosure_tier))].sort(byText);
  const org = select(controls, 'Institution', [['', 'All institutions'], ...orgs.map((x) => [x, x])]);
  const tier = select(controls, 'Document tier', [['', 'All disclosure tiers'], ...tiers.map((x) => [x, tierLabels[x] ?? humanize(x)])]);
  const panel = el('div');
  parent.append(controls, panel);
  const groups = new Map();
  for (const d of source) {
    const id = JSON.stringify([d.organization, d.disclosure_tier]);
    if (!groups.has(id)) groups.set(id, {org: d.organization, tier: d.disclosure_tier, cells: new Map()});
    groups.get(id).cells.set(d.domain, d);
  }
  function render() {
    panel.replaceChildren();
    const tbody = table(panel, 'Verified disclosure by institution and best available document tier',
      ['Institution', 'Best document tier', ...domains.map(humanize)]);
    const matches = [...groups.values()].filter((g) =>
      (!org.value || g.org === org.value) && (!tier.value || g.tier === tier.value) &&
      [...g.cells.values()].some((c) => c.N > 0));
    for (const group of matches.sort((a, b) => byText(a.org, b.org) || byText(a.tier, b.tier))) {
      const tr = row(tbody, group.org);
      tr.append(el('td', tierLabels[group.tier] ?? humanize(group.tier)));
      for (const domain of domains) {
        const c = group.cells.get(domain);
        if (!c?.N) {
          tr.append(el('td', 'No sampled release units', 'atlas-note'));
          continue;
        }
        const td = el('td', null, c.observed ? 'atlas-observed' : '');
        const share = fraction.format(c.observed / c.N);
        td.append(el('span', `${count.format(c.observed)} / ${count.format(c.N)} checked (${share})`));
        td.append(el('small', `Unknown: ${count.format(c.unknown)} · N/A: ${count.format(c.not_applicable)}`, 'atlas-note'));
        tr.append(td);
      }
    }
    if (!matches.length) panel.append(el('p', 'No release units match those filters.', 'atlas-note'));
  }
  org.addEventListener('change', render);
  tier.addEventListener('change', render);
  render();
}

function design(parent, data, ctx, open, labels) {
  const institution = (unit) => labels.get(unit.publisher)?.publisher ?? unit.publisher;
  parent.append(el('h3', 'Design space'));
  parent.append(el('p', 'Compare documented technical choices for the same problem. Multiple techniques can coexist in one recipe; no evidence is not a negative result and observed concentration is not an industry standard.', 'atlas-note'));
  const relevant = ctx.edges.filter((r) =>
    (r.relation === 'adopts' || r.relation === 'rejects_in_ablation') && ctx.taxonomy.get(r.concept_id)?.problem_group);
  const groupOf = (r) => ctx.taxonomy.get(r.concept_id).problem_group;
  const groupKeys = [...new Set([...ctx.taxonomy.values()].map((c) => c.problem_group).filter(Boolean))]
    .sort((a, b) => Number(relevant.some((r) => groupOf(r) === b)) - Number(relevant.some((r) => groupOf(r) === a)) || byText(a, b));
  const control = el('div', null, 'atlas-controls');
  const selectGroup = select(control, 'Technical problem', groupKeys.map((key) => [key, humanize(key)]));
  const body = el('div');
  parent.append(control, body);
  function render() {
    const selected = selectGroup.value;
    const cohort = relevant.filter((r) => groupOf(r) === selected);
    const initiatives = [...new Set(cohort.map((r) => r.release_unit_id))].map((id) => ctx.units.get(id))
      .sort((a, b) => byText(institution(a), institution(b)) || byText(a.name, b.name));
    body.replaceChildren();
    if (!cohort.length) {
      body.append(el('p', `${notDisclosed} for this problem group.`, 'atlas-note'));
      return;
    }
    const finding = records(data.gap_diagnostics?.gaps).find((g) =>
      g.detector === 'design_space_divergence' && g.coverage?.problem_group === selected);
    const note = ['Comparison is within the evidence sample.'];
    if (finding?.coverage) {
      const c = finding.coverage;
      note.push(`Detector: ${humanize(finding.status)} across ${count.format(c.org_count)} institutions and ${count.format(c.release_unit_count)} release units.`);
      if (typeof c.mean_inter_org_jaccard_distance === 'number') {
        note.push(`Mean inter-institution Jaccard distance: ${c.mean_inter_org_jaccard_distance.toFixed(2)} (observed portfolios only).`);
      }
    }
    body.append(el('p', note.join(' '), 'atlas-note'));
    const tbody = table(body, `${humanize(selected)} · documented choices by release unit`,
      ['Institution / ReleaseUnit', 'Documented adoption', 'Rejected in ablation']);
    for (const unit of initiatives) {
      const unitRows = cohort.filter((r) => r.release_unit_id === unit.release_unit_id);
      const tr = row(tbody, `${institution(unit)} · ${unit.name}`);
      for (const relation of ['adopts', 'rejects_in_ablation']) {
        const td = el('td');
        td.append(citedList(unitRows.filter((r) => r.relation === relation), ctx, open));
        tr.append(td);
      }
    }
  }
  selectGroup.addEventListener('change', render);
  render();
}

export async function matrix(root, data) {
  const labels = await institutionDisplay();
  const ctx = catalog(data);
  const controls = el('div', null, 'atlas-controls');
  const view = select(controls, 'Matrix view', [['disclosure', 'Disclosure completeness'], ['design', 'Design space']]);
  const current = el('section');
  root.append(controls, current);
  const open = evidencePanel(root, ctx);
  function render() {
    current.replaceChildren();
    if (view.value === 'design') design(current, data, ctx, open, labels);
    else disclosure(current, data.statistics, labels);
  }
  view.addEventListener('change', render);
  render();
}

const architectureGroups = new Set(['expert_routing', 'hybrid_architecture', 'multimodal_architecture', 'long_context_attention']);
const servingGroups = new Set(['collective_communication', 'kernel_efficiency', 'kv_cache_management', 'low_precision_compute', 'reasoning_budget', 'serving_scheduler', 'speculative_decoding', 'long_context_attention']);
const parameterMetrics = new Set(['total_params', 'active_params', 'context_length', 'context_tokens']);
const dataLabels = new Set(['training_tokens', 'training_data_tokens', 'training_compute', 'training_flops']);
const nonAdoptionStances = new Set(['baseline_compared', 'cited_only', 'not_disclosed']);
const sections = [
  ['Architecture & scale', (c, r) => parameterMetrics.has(r.metric) || (architectureGroups.has(c?.problem_group) && r.observed_usage_stage !== 'inference')],
  ['Data & training compute', (c, r) => c?.domains?.includes('data') || dataLabels.has(r.metric) ||
    r.relation === 'trained_on' || ['parallel_training', 'collective_communication'].includes(c?.problem_group) && r.observed_usage_stage === 'training'],
  ['Post-training', (c) => c?.problem_group === 'agent_rl'],
  ['Inference', (c, r) => r.observed_usage_stage === 'inference' ||
    (servingGroups.has(c?.problem_group) && ['serving_scheduler', 'kv_cache_management', 'kernel_efficiency'].includes(c?.problem_group) && r.observed_usage_stage !== 'training')],
  ['Evaluation', (c, r) => r.relation === 'evaluated_on' || c?.domains?.includes('evaluation') ||
    (r.metric === 'score' && 'benchmark' in (r.conditions ?? {}))],
];

function detailsFor(unit, ctx) {
  const variations = records(unit.variant_ids).map((id) => ctx.variants.get(id)).filter(Boolean);
  const docs = [...new Set(variations.map((v) => v.document_id))].map((id) => ctx.documents.get(id)).filter(Boolean);
  const list = el('ul');
  for (const d of docs.sort((a, b) => byText(a.disclosure_tier, b.disclosure_tier))) {
    const info = [tierLabels[d.disclosure_tier] ?? humanize(d.disclosure_tier), d.source_kind].filter(Boolean).join(' · ');
    const li = el('li');
    li.append(safeLink(d.url, info) ?? el('span', info));
    list.append(li);
  }
  return docs.length ? list : el('span', notDisclosed, 'atlas-note');
}

function compareItems(unit, ctx) {
  const seenFacts = new Set(ctx.edges.filter((x) => x.release_unit_id === unit.release_unit_id).flatMap((x) => records(x.fact_ids)));
  // Do not reintroduce a Phase 2 adoption or rejection discarded by the graph gate.
  return [...ctx.edges, ...ctx.facts.filter((x) => !seenFacts.has(x.fact_id) && nonAdoptionStances.has(x.stance)), ...ctx.experiments]
    .filter((r) => r.release_unit_id === unit.release_unit_id);
}

export function compare(root, data) {
  const ctx = catalog(data);
  root.append(el('p', 'Compare published recipes at the normalized ReleaseUnit level. Variant scope and benchmark conditions stay attached to each observation. Missing fields are not “not adopted”; reported results are not ranked across different protocols.', 'atlas-note'));
  const units = [...ctx.units.values()].sort((a, b) => byText(a.publisher, b.publisher) || byText(a.name, b.name));
  if (!units.length) {
    root.append(el('p', 'No release units in this snapshot.', 'atlas-note'));
    return;
  }
  const controls = el('div', null, 'atlas-controls');
  const options = units.map((u) => [u.release_unit_id, `${u.publisher} · ${u.name}`]);
  const exemplars = [...new Set(ctx.edges.map((x) => x.release_unit_id))];
  const a = select(controls, 'Release unit A', options, exemplars[0] ?? options[0][0]);
  const b = select(controls, 'Release unit B', options, exemplars.find((id) => id !== a.value) ??
    options.find(([id]) => id !== a.value)?.[0] ?? a.value);
  const body = el('div');
  root.append(controls, body);
  const open = evidencePanel(root, ctx);
  function render() {
    const selected = [ctx.units.get(a.value), ctx.units.get(b.value)];
    if (selected.some((u) => !u)) return;
    body.replaceChildren();
    const rows = selected.map((u) => compareItems(u, ctx));
    const tbody = table(body, 'Evidence-backed recipe comparison', ['Technical recipe', ...selected.map((u) => u.name)]);
    const add = (title, values) => {
      const tr = row(tbody, title);
      for (const value of values) {
        const td = el('td');
        td.append(value);
        tr.append(td);
      }
    };
    add('Release date / institution', selected.map((u) => `${u.first_catalog_date ?? 'Unknown date'} · ${u.publisher}`));
    add('Variants', selected.map((u) => records(u.variant_ids).map((id) => variantLabel(ctx, id)).join(', ') || 'No linked variant'));
    for (const [title, include] of sections) {
      add(title, rows.map((items) => citedList(items.filter((r) => include(ctx.taxonomy.get(r.concept_id), r)), ctx, open)));
    }
    const covered = (r) => sections.some(([, include]) => include(ctx.taxonomy.get(r.concept_id), r));
    const uncertain = rows.map((items) => items.filter((r) => !covered(r)));
    if (uncertain.some((r) => r.length)) add('Other evidence · scope not established', uncertain.map((r) => citedList(r, ctx, open)));
    add('Disclosure tiers & publisher documents', selected.map((u) => detailsFor(u, ctx)));
    add('Checked domain evidence', selected.map((u, idx) => {
      const result = new Set(rows[idx].flatMap((r) => ctx.taxonomy.get(r.concept_id)?.domains ?? []));
      return domains.filter((d) => result.has(d)).map(humanize).join(', ') || notDisclosed;
    }));
  }
  a.addEventListener('change', render);
  b.addEventListener('change', render);
  render();
}
