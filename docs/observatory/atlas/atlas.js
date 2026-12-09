import {crossingData, crossingWatchlist} from './crossing.js';

const view = document.querySelector('#atlas-view');
const nav = document.querySelector('#atlas-nav');
const status = document.querySelector('#atlas-snapshot');
const domains = ['data', 'algorithm', 'infrastructure', 'evaluation'];
const domainName = Object.fromEntries(domains.map(x => [x, x[0].toUpperCase() + x.slice(1)]));
const detectors = {
  infra_lag: 'Infrastructure lag',
  design_space_divergence: 'Design space',
  eval_lag: 'Evaluation lag',
  evidence_gap: 'Evidence gaps',
};
const stages = ['Academic Frontier', 'Early Flagship', 'Industry Standard', 'Infra Commoditized'];
const html = (tag, text, cls) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
};
const svgEl = (tag, attrs = {}) => {
  const el = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, val] of Object.entries(attrs)) el.setAttribute(key, val);
  return el;
};
const link = (label, href) => Object.assign(html('a', label), {href});
function external(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' && !parsed.username && !parsed.password ? parsed.href : null;
  } catch { return null; }
}
function section(root, heading, description) {
  const el = html('section', undefined, 'atlas-section');
  el.append(html('h2', heading));
  if (description) el.append(html('p', description, 'atlas-note'));
  root.append(el);
  return el;
}
function rows(container, entries) {
  const list = html('ul', undefined, 'atlas-folio');
  for (const [title, description, href] of entries) {
    const item = html('li');
    item.append(href ? link(title, href) : html('strong', title));
    if (description) item.append(html('p', description));
    list.append(item);
  }
  container.append(list);
}
function titleCase(value) { return (value ?? 'unknown').replaceAll('_', ' '); }
function names(data) { return new Map(data.taxonomy.map(x => [x.concept_id, x.canonical_name])); }

function overview(root, data) {
  const c = data.metadata.coverage;
  const counts = html('dl', undefined, 'atlas-counts');
  for (const [label, value] of [
    ['Normalized release units', c.eligible_release_units],
    ['Catalog variants at cutoff', data.metadata.normalized_counts.model_variants],
    ['Unique source documents', data.metadata.normalized_counts.documents],
    ['Documents with completed extraction', c.complete_documents],
  ]) {
    const block = html('div');
    block.append(html('dt', label), html('dd', value));
    counts.append(block);
  }
  root.append(counts);
  const trend = section(root, 'Six-month adoption record',
    'Release-unit counts in the observed corpus. Each cell shows verified adoption / eligible release units. Unknown observations are not negative evidence.');
  const monthly = data.statistics.adoption_trends.monthly;
  const periods = [...new Set(monthly.map(r => r.period))].sort().slice(-6);
  const table = html('table');
  const caption = html('caption', 'Quarterly context is available in the snapshot JSON. Monthly dates use the catalog release proxy.');
  table.append(caption);
  const head = html('thead'), tbody = html('tbody'), tr = html('tr');
  for (const v of ['Domain', ...periods]) { const th = html('th', v); th.scope = 'col'; tr.append(th); }
  head.append(tr); table.append(head, tbody);
  const heat = new Map(monthly.map(r => [`${r.domain}/${r.period}`, r]));
  for (const d of domains) {
    const row = html('tr'), th = html('th', domainName[d]); th.scope = 'row'; row.append(th);
    for (const period of periods) {
      const cell = heat.get(`${d}/${period}`);
      const td = html('td', !cell?.N ? '—' : `${cell.observed}/${cell.N}`);
      if (cell?.observed) td.className = 'atlas-observed';
      if (cell?.unknown) td.append(html('small', `${cell.unknown} unknown`));
      row.append(td);
    }
    tbody.append(row);
  }
  const scroller = html('div', undefined, 'atlas-scroll');
  scroller.tabIndex = 0; scroller.setAttribute('aria-label', 'Monthly adoption table');
  scroller.append(table); trend.append(scroller);
  const recent = section(root, 'Emerging concepts', 'Positive six-month momentum in observed co-occurrences, not industry growth or novelty.');
  const pairRows = data.cooccurrence.edges.filter(e => e.scope === 'document' && e.momentum_score > 0);
  const ranked = [...new Map(pairRows.sort((a,b) => a.momentum_score - b.momentum_score)
    .flatMap(e => [[e.source, e.momentum_score], [e.target, e.momentum_score]])).entries()]
    .sort((a,b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 6);
  const labels = names(data);
  if (ranked.length) rows(recent, ranked.map(([id, slope]) => [labels.get(id) ?? id, `Best document-link slope: ${slope.toFixed(2)} release units/month.`, '#landscape']));
  else recent.append(html('p', 'No positive momentum is observable in this six-month slice. Earlier checked concepts remain in the landscape.'));
  const gaps = section(root, 'Research leads', 'Selected across detector types; scores are not comparable across detectors.');
  const leads = Object.keys(detectors).map(id => data.gap_diagnostics.gaps.find(g => g.detector === id)).filter(Boolean);
  if (leads.length) rows(gaps, leads.map(g => [g.concept_ids.map(id => labels.get(id) ?? id).join(' / '), g.reason, '#radar']));
  else gaps.append(html('p', 'No qualified leads in this snapshot.'));
  const briefs = section(root, 'Selected technical briefs');
  rows(briefs, data.briefTemplates.topics.map(b => [b.title, '', '#briefs']));
}

function radar(root, data, signals) {
  const plate = section(root, 'Research Radar',
    'Four fields and four stages. A dot requires a stage-specific evidence chain; the empty rings do not mean no research or no adoptions.');
  const labels = names(data);
  const byId = new Map(data.cooccurrence.nodes.map(n => [n.concept_id, n]));
  const taxonomy = new Map(data.taxonomy.map(n => [n.concept_id, n]));
  const kg = data.technical_kg.edges;
  const map = svgEl('svg', {viewBox:'0 0 440 374', role:'img', 'aria-labelledby':'radar-title radar-desc', class:'atlas-radar'});
  const title = svgEl('title', {id:'radar-title'}); title.textContent = 'Technical maturity radar';
  const desc = svgEl('desc', {id:'radar-desc'}); map.append(title, desc);
  const cy = 185;
  [35, 70, 110, 150].forEach(r => map.append(svgEl('circle', {cx:220,cy,r,class:'atlas-ring'})));
  map.append(svgEl('path', {d:'M 70 185 H 370 M 220 35 V 335', class:'atlas-axis'}));
  const positions = [[110,68],[330,68],[330,312],[110,312]];
  const angles = [-3*Math.PI/4,-Math.PI/4,Math.PI/4,3*Math.PI/4];
  const byConcept = new Map();
  const unplaced = [];
  for (const g of data.gap_diagnostics.gaps) {
    const ids = new Set(g.concept_ids);
    const gUnits = new Set(g.release_unit_ids);
    const adopted = kg.filter(e => e.relation === 'adopts' && e.stance === 'adopted_production' && e.flagship
      && e.release_scoped && ids.has(e.concept_id) && gUnits.has(e.release_unit_id));
    // Only explicitly scoped flagship adoption supports placement. A gap can cite
    // several mechanisms; do not transfer one mechanism's evidence to its peers.
    let positioned = false;
    for (const edge of adopted) {
      const cid = edge.concept_id;
      const d = byId.get(cid)?.primary_domain ?? taxonomy.get(cid)?.domains?.[0];
      if (!domains.includes(d)) continue;
      if (!byConcept.has(cid)) byConcept.set(cid, {cid,d,stage:1,units:new Set()});
      byConcept.get(cid).units.add(edge.release_unit_id);
      positioned = true;
    }
    if (!positioned) unplaced.push(g);
  }
  const classified = [...byConcept.values()].sort((a,b) => a.cid.localeCompare(b.cid));
  const unitNames = new Map(data.units.map(u => [u.release_unit_id,u.name]));
  desc.textContent = `${classified.length} scoped flagship placements. ${unplaced.length} leads lack a calibrated stage.`;
  for (const [i, d] of domains.entries()) {
    const [x,y] = positions[i];
    const t = svgEl('text',{x,y,'text-anchor':'middle',class:'atlas-svg-label','data-domain':d});
    t.textContent = domainName[d]; map.append(t);
    const dots = classified.filter(p => p.d === d);
    const maxDots = 7;
    for (const [j, p] of dots.slice(0, maxDots).entries()) {
      const a = angles[i] + (j-(Math.min(dots.length,maxDots)-1)/2)*0.19;
      const radius = 54;
      const mark = svgEl('circle',{cx:220+radius*Math.cos(a),cy:cy+radius*Math.sin(a),r:5,class:'atlas-radar-dot','data-domain':d});
      const tip = svgEl('title'); tip.textContent = labels.get(p.cid) ?? p.cid; mark.append(tip);
      map.append(mark);
    }
    if (dots.length > maxDots) {
      const extra = svgEl('text',{x,y:y+17,'text-anchor':'middle',class:'atlas-svg-label'});
      extra.textContent = `+${dots.length-maxDots} in ledger`; map.append(extra);
    }
  }
  const chart = html('div', undefined, 'atlas-radar-plate'); chart.append(map);
  const legend = html('ol', undefined, 'atlas-stage-key');
  for (const [index, label] of stages.entries()) {
    const count = classified.filter(x => x.stage === index).length;
    legend.append(html('li', `${label} · ${count} placed`));
  }
  chart.append(legend); plate.append(chart);
  if (classified.length) rows(plate, classified.map(({d,cid,units}) => [
    labels.get(cid) ?? cid,
    `${domainName[d]} · Early Flagship · ${[...units].map(id => unitNames.get(id) ?? id).join(', ')}`,
  ]));
  plate.append(html('p', `${unplaced.length} leads have no placeable concept. Inspect the register below. Placement is based on observed scope, not a probability.`, 'atlas-note'));
  crossingWatchlist(root, signals, data.taxonomy);
  const search = section(root, 'Gap register');
  const controls = html('div', undefined, 'atlas-controls');
  controls.setAttribute('role','group'); controls.setAttribute('aria-label','Gap category');
  const result = html('div');
  const ev = new Map(data.evidence.map(e => [e.evidence_id, e]));
  const units = new Map(data.units.map(u => [u.release_unit_id, u.name]));
  const buttons = [];
  function select(id) {
    for (const b of buttons) b.setAttribute('aria-pressed', String(b.dataset.detector === id));
    result.replaceChildren(html('p', data.gap_diagnostics.detectors[id]?.interpretation ?? 'No inventory.', 'atlas-note'));
    const gaps = data.gap_diagnostics.gaps.filter(g => g.detector === id);
    if (!gaps.length) result.append(html('p', 'No lead passed the coverage checks. This does not demonstrate absence.'));
    for (const g of gaps) {
      const card = html('article', undefined, 'atlas-card');
      const label = g.concept_ids.map(cid => labels.get(cid) ?? cid).join(' / ');
      card.append(html('h3',label),html('p',g.reason));
      const h = data.hypotheses.hypotheses.find(x => x.gap_id === g.gap_id);
      if (!h) card.append(html('p','No candidate hypothesis attached.'));
      else {
        card.append(html('p', h.research_question), html('p',`${titleCase(h.status)} · ${titleCase(h.generator)} · literature metadata: ${titleCase(h.novelty_status)}`, 'atlas-kicker'));
        const fields = html('dl', undefined, 'atlas-research-fields');
        for (const [name, value] of [
          ['Evidence basis', h.release_unit_ids.map(u => units.get(u) ?? u).join(', ')],
          ['Mechanism', h.mechanism],
          ['Engineering constraints', h.engineering_risks.join('; ')],
          ['Experiment', h.mve.intervention],
          ['Baseline', h.mve.baseline],
          ['Fixed conditions', h.mve.fixed_conditions.join('; ')],
          ['Metrics', h.mve.metrics.join(', ')],
          ['Falsification', h.mve.falsification_criterion],
        ]) fields.append(html('dt',name),html('dd',value));
        card.append(fields);
        const papers = html('details');
        papers.append(html('summary','Related work and source evidence'), html('p','Search results are metadata leads, not a systematic novelty review.', 'atlas-note'));
        rows(papers, h.literature.papers.slice(0, 5).map(p => [p.title, p.published_date, external(p.url)]));
        for (const eid of h.evidence_ids) {
          const e = ev.get(eid);
          if (!e) continue;
          const quote = html('blockquote', e.verbatim_quote, 'atlas-quote');
          const u = external(e.source_url);
          if (u) quote.append(html('br'), link(`Source · ${e.section_path.join(' / ')}`, u));
          papers.append(quote);
        }
        card.append(papers);
      }
      result.append(card);
    }
  }
  for (const [id,label] of Object.entries(detectors)) {
    const b = html('button',label);
    b.dataset.detector = id; b.type = 'button'; b.addEventListener('click', () => select(id));
    buttons.push(b); controls.append(b);
  }
  search.append(controls, result); select(Object.keys(detectors)[0]);
}

const routes = {
  overview,
  landscape: async (root, data) => {
    const [m, signals] = await Promise.all([import('./landscape.js'), crossingData()]);
    m.landscape(root, {...data, signals});
  },
  matrix: async (...args) => (await import('./matrix.js')).matrix(...args),
  evolution: async (root, data) => {
    const [m, signals] = await Promise.all([import('./landscape.js'), crossingData()]);
    m.evolution(root, {...data, signals});
  },
  radar: async (root, data) => radar(root, data, await crossingData()),
  compare: async (...args) => (await import('./matrix.js')).compare(...args),
  briefs: async (root, data) => {
    const legacyTopics = await json('../topics.json').catch(() => null);
    return (await import('./briefs.js')).briefs(root, {...data, legacyTopics});
  },
};
async function json(path) {
  const r = await fetch(path, {cache:'no-cache', credentials:'same-origin'});
  if (!r.ok) throw new Error(`Unavailable: ${path}`);
  return r.json();
}
function failed(root, msg) {
  const p = html('p', msg, 'atlas-note');
  p.setAttribute('role','alert');
  root.replaceChildren(p, link('Open static Observatory', '../'));
}
async function start() {
  const data = await json('./data.json');
  if (data?.metadata?.schema_version !== 1 || !Array.isArray(data.evidence) || !Array.isArray(data.units)) throw new Error('Unknown snapshot');
  const {metadata} = data;
  status.textContent = `Evidence cutoff ${metadata.as_of} UTC · catalog ${metadata.catalog_sha256.slice(0,12)} · prospective pilot`;
  json('../../data/catalog-version.json').then(current => {
    if (current.catalog_sha256 !== metadata.catalog_sha256) {
      status.append(document.createTextNode(' · The live catalog is newer or differs; this atlas retains the frozen evidence cohort.'));
    }
  }).catch(() => status.append(document.createTextNode(' · Live catalog version unavailable.')));
  let sequence = 0;
  const route = async (focus = false) => {
    const fragment = location.hash.slice(1);
    if (fragment === 'atlas-view') return;
    const key = Object.hasOwn(routes,fragment) ? fragment : 'overview';
    const seq = ++sequence;
    for (const a of nav.querySelectorAll('a')) {
      if (a.hash === `#${key}`) a.setAttribute('aria-current','page');
      else a.removeAttribute('aria-current');
    }
    const panel = html('div');
    view.setAttribute('aria-busy','true');
    try {
      await routes[key](panel,data);
      if (seq !== sequence) return;
      view.replaceChildren(panel);
      view.dataset.view = key;
      if (focus) view.focus({preventScroll:true});
    } catch (error) {
      if (seq === sequence) failed(view, 'This view is unavailable. The static archive is still available.');
      console.error(error);
    } finally {
      if (seq === sequence) view.removeAttribute('aria-busy');
    }
  };
  window.addEventListener('hashchange', () => route(true));
  if (location.hash === '#atlas-view') history.replaceState(null,'', '#overview');
  await route();
}
start().catch(error => {
  view.removeAttribute('aria-busy');
  status.textContent = 'No valid atlas data loaded.';
  failed(view,'The evidence bundle could not be loaded. Try again or open the archived view.');
  console.error(error);
});
