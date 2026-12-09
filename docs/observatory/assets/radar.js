/* V2.2 Research Radar. Observed maturity is not predicted probability or prevalence. */
(() => {
  'use strict';

  const domains = {
    data: 'Data', algorithm: 'Algorithm', infrastructure: 'Infrastructure', evaluation: 'Evaluation',
  };
  const targetLabels = { lab_to_flagship: 'Lab → Flagship', lab_to_infra: 'Lab → Infra' };
  const detectorLabels = {
    infra_lag: 'Infra Lag', design_space_divergence: 'Design Space Divergence',
    eval_lag: 'Eval Lag', evidence_gap: 'Evidence Gap',
  };
  const stageLabels = ['Academic Frontier', 'Early Flagship', 'Industry Standard', 'Infra Commoditized'];
  const maturityRules = [
    'An observed arXiv v1 paper is present in the signal snapshot.',
    'At least one scoped flagship adoption has verified evidence.',
    'Cross-organization proxy: at least two independently named organizations with verified, scoped flagship adoption. This is not a prevalence estimate.',
    'Stricter proxy: cross-organization adoption and verified implementation in at least two distinct frameworks in the fact graph. Individual release-note matches do not establish commoditization.',
  ];
  const lanes = {
    academic: 'Academic paper',
    early_echo: 'Report citation / ablation',
    flagship: 'Flagship adoption',
    infra: 'Framework support',
  };
  const laneKeys = Object.keys(lanes);
  const validMonth = /^\d{4}-(0[1-9]|1[0-2])$/;
  function monthSpan(first, last) {
    const index = (ym) => Number(ym.slice(0, 4)) * 12 + Number(ym.slice(5)) - 1;
    const start = index(first), stop = index(last);
    return Array.from({length: Math.min(120, stop - start + 1)}, (_, i) => {
      const n = Math.max(start, stop - 119) + i;
      return `${Math.floor(n / 12)}-${String(n % 12 + 1).padStart(2, '0')}`;
    });
  }
  const lookup = (id) => document.getElementById(id);
  const asRows = (data) => Array.isArray(data) ? data : [];
  const count = new Intl.NumberFormat('en');
  const decimal = new Intl.NumberFormat('en', {maximumFractionDigits: 3});
  const trendText = (text) => typeof text === 'string' && text ? text.replaceAll('_', ' ') : 'Not disclosed';
  const element = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined && text !== null) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };
  const button = (text, fn) => {
    const b = element('button', text);
    b.type = 'button';
    b.addEventListener('click', fn);
    return b;
  };
  function link(url, label) {
    try {
      const target = new URL(url);
      if (target.protocol === 'https:' && !target.username && !target.password) {
        const a = element('a', label);
        a.href = target.href;
        a.rel = 'noreferrer noopener';
        return a;
      }
    } catch { /* An invalid provenance URL is never made clickable. */ }
    return element('span', label);
  }
  function list(items) {
    const el = element('ul');
    for (const item of items) {
      const node = element('li');
      node.append(item);
      el.append(node);
    }
    return el;
  }
  function empty(text) { return element('p', text, 'atlas-note'); }
  function setPressed(buttons, selected) {
    for (const [id, control] of buttons) control.setAttribute('aria-pressed', String(id === selected));
  }
  async function fetchJSON(path) {
    try {
      const response = await fetch(path, {credentials: 'same-origin', cache: 'no-cache'});
      return response.ok ? await response.json() : null;
    } catch {
      return null;
    }
  }
  function renderChart(node, height, option, click) {
    if (!window.echarts || !window.ARCHIVAL_TOKENS) {
      node.replaceChildren(empty('Chart could not load. The source-backed ledger is available below.'));
      return;
    }
    const oldChart = window.echarts.getInstanceByDom(node);
    if (oldChart) oldChart.dispose();
    node.observatoryResize?.disconnect();
    const chart = window.echarts.init(node, 'archival-observatory', {renderer: 'svg', height});
    chart.setOption({...option, animation: false, tooltip: {...option.tooltip, renderMode: 'richText', confine: true}});
    if (click) chart.on('click', 'series', click);
    if (typeof ResizeObserver !== 'undefined') {
      node.observatoryResize = new ResizeObserver(() => chart.resize({height}));
      node.observatoryResize.observe(node);
    }
  }

  function maturityRows(atlas, trajectories, verified) {
    const cooccurrence = new Map(asRows(atlas.cooccurrence?.nodes).map((n) => [n.concept_id, n.primary_domain]));
    const taxonomy = asRows(atlas.taxonomy);
    const adoption = new Map();
    const implementation = new Map();
    function reserve(map, cid, actor) {
      if (!map.has(cid)) map.set(cid, new Set());
      map.get(cid).add(actor);
    }
    for (const edge of asRows(atlas.technical_kg?.edges)) {
      const refs = asRows(edge.evidence_ids);
      if (!edge.concept_id || !refs.length || !refs.every((id) => verified.has(id))) continue;
      if (edge.relation === 'adopts' && edge.stance === 'adopted_production' && edge.flagship && edge.release_scoped && edge.org) {
        reserve(adoption, edge.concept_id, edge.org);
      }
      if (edge.relation === 'implements' && edge.source) reserve(implementation, edge.concept_id, edge.source);
    }
    return taxonomy.map((concept) => {
      const id = concept.concept_id;
      const orgs = adoption.get(id)?.size ?? 0;
      const frameworks = implementation.get(id)?.size ?? 0;
      const research = asRows(trajectories?.concepts?.[id]?.events).some((event) =>
        event.stage === 'academic' && event.date_basis === 'arXiv v1 publication');
      const stage = orgs >= 2 && frameworks >= 2 ? 3 : orgs >= 2 ? 2 : orgs ? 1 : research ? 0 : null;
      const domain = cooccurrence.get(id) ?? asRows(concept.domains).find((d) => Object.hasOwn(domains, d));
      return { id, name: concept.canonical_name, domain, stage, orgs, frameworks };
    }).sort((a, b) => a.name.localeCompare(b.name));
  }
  function renderMaturity(atlas, trajectories, verified, showConcept) {
    const rows = maturityRows(atlas, trajectories, verified);
    const placed = rows.filter((row) => row.stage !== null && Object.hasOwn(domains, row.domain));
    const releaseCount = asRows(atlas.units).length;
    const disclosedUnits = atlas.metadata?.coverage?.release_units_with_graph_quote;
    const unknownShare = releaseCount > 0 && Number.isInteger(disclosedUnits) && disclosedUnits >= 0 && disclosedUnits <= releaseCount
      ? `${decimal.format((releaseCount - disclosedUnits) * 100 / releaseCount)}% of ReleaseUnits lack a graph quote (not a non-adoption rate)`
      : 'Share without a graph quote not available';
    const scope = lookup('maturity-scope');
    scope.textContent = `Maturity unit: concept (N = ${rows.length}, ${placed.length} placed); evidence universe: ${releaseCount} canonical ReleaseUnits · core snapshot ${atlas.metadata?.as_of ?? 'not dated'} · ${unknownShare}.`;
    const note = lookup('maturity-legend');
    const ruleItems = element('ol', undefined, 'atlas-stage-key');
    for (const [i, rule] of maturityRules.entries()) {
      const item = element('li');
      const total = placed.filter((p) => p.stage === i).length;
      item.append(element('strong', `${stageLabels[i]} · ${total}`), element('div', rule));
      ruleItems.append(item);
    }
    note.replaceChildren(ruleItems, empty('Unplaced concepts have no eligible observation in this snapshot.'));
    const chartNode = lookup('maturity-chart');
    const tokens = window.ARCHIVAL_TOKENS;
    if (tokens && placed.length) {
      const series = Object.entries(domains).map(([domain, label], domainIndex) => {
        const data = [];
        for (const [stage] of stageLabels.entries()) {
          const subset = placed.filter((p) => p.domain === domain && p.stage === stage);
          subset.forEach((point, i) => {
            const span = 76;
            const angle = domainIndex * 90 + 7 + span * ((i + 0.5) / subset.length);
            // Deterministic small radial offsets stop neighboring names from sharing a point.
            const radius = stage + 0.5 + (subset.length <= 4 ? 0 : ((i % 3) - 1) * 0.14);
            data.push({ value: [radius, angle], name: point.name, concept_id: point.id, stage });
          });
        }
        return {
          name: label, type: 'scatter', coordinateSystem: 'polar', encode: { radius: 0, angle: 1 },
          symbol: ['circle', 'diamond', 'triangle', 'rect'][domainIndex],
          symbolSize: 7, itemStyle: {color: tokens.domains[domain], opacity: 0.86}, data,
        };
      });
      renderChart(chartNode, 400, {
        legend: {bottom: 0, data: Object.values(domains), textStyle: {fontSize: 11}},
        polar: {center: ['50%', '46%'], radius: ['0%', '77%']},
        angleAxis: {type: 'value', min: 0, max: 360, interval: 90, axisLine: {show: false},
          axisTick: {show: false}, axisLabel: {show: false}, splitLine: {show: true}},
        radiusAxis: {type: 'value', min: 0, max: 4, interval: 1, axisLine: {show: false},
          axisTick: {show: false}, axisLabel: {show: false}, splitLine: {show: true}},
        series,
        tooltip: {formatter: (p) => `${p.data.name}\n${domains[Object.keys(domains)[p.seriesIndex]]} · ${stageLabels[p.data.stage]}`},
      }, (event) => showConcept(event.data.concept_id, true));
    } else chartNode.replaceChildren(empty('No stage-qualified concepts to plot, or chart engine unavailable.'));
    const search = lookup('maturity-search');
    const registry = lookup('maturity-registry');
    function refresh() {
      const query = search.value.trim().toLowerCase();
      const visible = rows.filter((r) => !query || r.name.toLowerCase().includes(query) || r.id.toLowerCase().includes(query));
      lookup('maturity-results').textContent = `${visible.length} of ${rows.length} concepts match.`;
      if (!visible.length) {
        registry.replaceChildren(empty('No concepts match your search.'));
        return;
      }
      const entries = element('ul', undefined, 'atlas-folio');
      for (const r of visible) {
        const li = element('li');
        const label = r.stage !== null ? stageLabels[r.stage] : 'Unplaced: not observed';
        li.append(button(r.name, () => showConcept(r.id, true)), element('p', `${domains[r.domain] ?? 'Domain unassigned'} · ${label}`));
        entries.append(li);
      }
      registry.replaceChildren(entries);
    }
    search.addEventListener('input', refresh);
    refresh();
  }

  function trajectoryRenderer(trajectories, taxonomy) {
    const panel = lookup('trajectory-panel');
    const chartNode = lookup('trajectory-chart');
    const eventsNode = lookup('trajectory-events');
    const labels = new Map(taxonomy.map((t) => [t.concept_id, t.canonical_name]));
    return (cid, moveFocus = false) => {
      const concept = trajectories?.concepts?.[cid];
      const title = lookup('trajectory-title');
      title.textContent = `Crossing trajectory · ${concept?.canonical_name ?? labels.get(cid) ?? cid}`;
      panel.hidden = false;
      if (moveFocus) {
        title.focus({preventScroll: true});
        panel.scrollIntoView({block: 'start'});
      }
      const monthCounts = new Map(asRows(concept?.months)
        .filter((r) => validMonth.test(r.month))
        .map((r) => [r.month, Number.isSafeInteger(r.paper_count_m) && r.paper_count_m >= 0 ? r.paper_count_m : null]));
      const events = asRows(concept?.events).filter((e) => Object.hasOwn(lanes, e.stage) && typeof e.date === 'string' && validMonth.test(e.date.slice(0, 7)));
      const observed = [...new Set([...monthCounts.keys(), ...events.map((event) => event.date.slice(0, 7))])].sort();
      const months = observed.length ? monthSpan(observed[0], observed.at(-1)) : [];
      const monthlyN = [...monthCounts.values()].filter((n) => n !== null).length;
      lookup('trajectory-scope').textContent = months.length
        ? `Observed arXiv v1 papers per month (N = ${monthlyN} dated monthly values) · ${months[0]} to ${months.at(-1)} · snapshot ${trajectories.as_of}. Missing months are not zero. Milestone dates use their recorded basis, not inferred adoption dates; their vertical positions are stages, not paper counts.`
        : 'No eligible public signal observations for this concept. This does not imply absence.';
      const previousChart = window.echarts?.getInstanceByDom(chartNode);
      if (previousChart) previousChart.dispose();
      chartNode.observatoryResize?.disconnect();
      if (months.length && window.ARCHIVAL_TOKENS) {
        const theme = window.ARCHIVAL_TOKENS;
        const series = [{
          name: 'Observed papers', type: 'line', showSymbol: false, connectNulls: false,
          data: months.map((month) => monthCounts.get(month) ?? null),
          color: theme.domains.algorithm, yAxisIndex: 0,
        }];
        for (const [stageIndex, key] of laneKeys.entries()) {
          const matched = events.filter((event) => event.stage === key);
          if (!matched.length) continue;
          series.push({ name: lanes[key], type: 'scatter', yAxisIndex: 1,
            symbol: ['circle', 'triangle', 'diamond', 'rect'][stageIndex], symbolSize: 8,
            color: theme.domains[Object.keys(domains)[stageIndex]],
            data: matched.map((event) => ({
              value: [event.date.slice(0, 7), stageIndex + 1], name: event.label, date: event.date,
            })),
          });
        }
        renderChart(chartNode, 350, {
          grid: {left: 44, right: 29, top: 55, bottom: 56},
          legend: {top: 5, type: 'scroll', textStyle: {fontSize: 10}},
          xAxis: {type: 'category', data: months, axisLabel: {hideOverlap: true, rotate: 35, fontSize: 10}},
          yAxis: [
            {type: 'value', name: 'Papers', min: 0, minInterval: 1, nameGap: 8, nameLocation: 'end'},
            {type: 'value', name: 'Stage', min: 0, max: 4, interval: 1, splitLine: {show: false}, nameGap: 8},
          ],
          series,
          tooltip: {formatter: (p) => p.seriesType === 'line'
            ? `${p.name} · ${p.value} papers` : `${p.data.date} · ${p.seriesName}\n${p.data.name}`},
        });
      } else chartNode.replaceChildren(empty('No eligible monthly count or milestone available to plot.'));
      const ledger = element('ol', undefined, 'p6-milestones');
      for (const [key, label] of Object.entries(lanes)) {
        const row = element('li');
        row.append(element('strong', label));
        const matches = events.filter((event) => event.stage === key);
        if (!matches.length) row.append(empty(key === 'academic' && monthlyN ? 'Monthly count is available; no individual milestone is attached.' : 'Not observed in this snapshot.'));
        for (const event of matches) {
          const entry = element('p');
          entry.append(`${event.date} · `, link(event.source_url, event.label || 'Recorded source'), ` · ${trendText(event.date_basis)}`);
          row.append(entry);
        }
        ledger.append(row);
      }
      if (monthlyN) {
        const details = element('details');
        details.append(element('summary', 'Read monthly observation counts'));
        details.append(list([...monthCounts].map(([month, n]) => n === null ? `${month} · Not observed` : `${month} · ${count.format(n)} papers`)));
        eventsNode.replaceChildren(ledger, details);
      } else eventsNode.replaceChildren(ledger);
    };
  }

  function renderWatchlist(watchlist, showConcept) {
    const controls = lookup('watch-controls');
    const target = new Map();
    let selected = Object.keys(targetLabels)[0];
    const available = Object.entries(watchlist?.horizons ?? {})
      .filter(([period, sheet]) => /^\d+$/.test(period) && sheet?.targets)
      .map(([period]) => Number(period)).sort((a, b) => a - b);
    const coverage = watchlist?.coverage ?? {};
    if (!watchlist) {
      lookup('watch-status').textContent = 'No versioned signal snapshot is available.';
      return;
    }
    let period = available[0] ?? watchlist.horizon_months;
    lookup('watch-scope').textContent = [
      watchlist.source_scope,
      `Observation window ${coverage.since ?? 'unknown'} to ${coverage.until ?? watchlist.as_of}; coverage: ${trendText(coverage.status)}.`,
      'Bands are heuristic watch priorities, not probabilities. Unobserved does not mean non-adoption.',
    ].filter(Boolean).join(' ');

    function refresh() {
      setPressed(target, selected);
      const sheet = watchlist.horizons?.[period] ?? watchlist;
      const group = sheet.targets?.[selected];
      const candidates = asRows(group?.candidates).filter((r) => r?.concept_id);
      const visible = candidates.slice(0, 15);
      const result = lookup('watch-list');
      if (!visible.length) {
        lookup('watch-status').textContent = 'No eligible watch signals for this selection.';
        result.replaceChildren();
        return;
      }
      lookup('watch-status').textContent = `Showing ${visible.length} ranked concepts · ${period}-month horizon · snapshot ${watchlist.as_of}.`;
      const cards = element('ol', undefined, 'p6-ranking');
      for (const [idx, row] of visible.entries()) {
        const card = element('li', undefined, 'p6-candidate');
        const rank = Number.isInteger(row.rank) && row.rank > 0 ? row.rank : idx + 1;
        const label = row.canonical_name || row.concept_id;
        const heading = element('h3');
        heading.append(button(label, () => showConcept(row.concept_id, true)));
        const band = ['High', 'Medium', 'Watch'].includes(row.rank_band) ? row.rank_band : 'Band not available';
        card.append(element('p', `Rank ${rank} · ${band}`, 'atlas-kicker'), heading,
          empty(row.current_stage === 'no_confirmed_actor_in_inventory' ? 'No confirmed actor in the current inventory.' : trendText(row.current_stage)));
        const drivers = asRows(row.drivers).slice(0, 3);
        if (drivers.length) {
          card.append(element('p', 'Top drivers', 'atlas-kicker'));
          card.append(list(drivers.map((driver) => {
            const direction = driver.contribution > 0 ? '↑ ' : driver.contribution < 0 ? '↓ ' : '';
            const value = Number.isFinite(driver.value) ? ` · ${decimal.format(driver.value)}` : '';
            return direction + (driver.label || trendText(driver.feature)) + value;
          })));
        }
        const papers = asRows(row.representative_papers).slice(0, 3);
        if (papers.length) {
          const reveal = element('details');
          reveal.append(element('summary', 'Representative arXiv papers'), list(papers.map((paper) =>
            link(paper.url, paper.title || 'Open paper'))));
          card.append(reveal);
        }
        cards.append(card);
      }
      result.replaceChildren(cards);
    }
    for (const [key, label] of Object.entries(targetLabels)) {
      const control = button(label, () => { selected = key; refresh(); });
      target.set(key, control);
      controls.append(control);
    }
    if (available.length > 1) {
      const label = element('label', 'Horizon');
      const select = element('select');
      for (const value of available) {
        const option = element('option', `${value} months`);
        option.value = String(value);
        select.append(option);
      }
      select.addEventListener('change', () => { period = Number(select.value); refresh(); });
      label.append(select);
      controls.append(label);
    }
    refresh();
    const initial = asRows((watchlist.horizons?.[period] ?? watchlist).targets?.[selected]?.candidates)[0];
    if (initial?.concept_id) showConcept(initial.concept_id);
  }

  function renderGaps(atlas, verified) {
    const diagnostics = atlas.gap_diagnostics ?? {};
    const units = new Map(asRows(atlas.units).map((u) => [u.release_unit_id, u.name]));
    const concepts = new Map(asRows(atlas.taxonomy).map((t) => [t.concept_id, t.canonical_name]));
    const attached = new Map();
    for (const hypothesis of asRows(atlas.hypotheses?.hypotheses)) {
      if (!attached.has(hypothesis.gap_id)) attached.set(hypothesis.gap_id, []);
      attached.get(hypothesis.gap_id).push(hypothesis);
    }
    const usable = asRows(diagnostics.gaps).filter((gap) =>
      asRows(gap.evidence_ids).length && gap.evidence_ids.every((id) => verified.has(id)));
    const linkedHypotheses = usable.reduce((n, gap) => n + (attached.get(gap.gap_id)?.length ?? 0), 0);
    const monthRange = asRows(diagnostics.window_months);
    const timeWindow = monthRange.length ? `${monthRange[0]} to ${monthRange.at(-1)}` : 'not available';
    lookup('gap-scope').textContent = `${usable.length} evidence-linked gap rows; ${linkedHypotheses} attached candidate hypotheses (unreviewed). Window ${timeWindow}. Concept groups and ReleaseUnits are scoped to available evidence, not a complete census.`;
    const controls = lookup('gap-controls');
    const categories = new Map();
    const result = lookup('gap-list');
    function evidence(evidenceIDs) {
      const reveal = element('details');
      reveal.append(element('summary', 'Read verified quotes'));
      for (const id of [...new Set(asRows(evidenceIDs))]) {
        const quote = verified.get(id);
        if (!quote) continue;
        const cite = element('p', undefined, 'atlas-cite');
        const locator = typeof quote.page_or_anchor === 'number' ? `p. ${quote.page_or_anchor}`
          : quote.page_or_anchor ? String(quote.page_or_anchor) : 'locator not available';
        cite.append(link(quote.source_url, 'Check the source'), ` · ${locator}`);
        reveal.append(element('blockquote', quote.verbatim_quote, 'atlas-quote'),
          element('p', asRows(quote.section_path).join(' › '), 'atlas-cite'), cite);
      }
      return reveal;
    }
    function hypothesisCard(hypothesis) {
      const card = element('article', undefined, 'atlas-card');
      card.append(element('p', `Candidate · ${trendText(hypothesis.status)} · novelty screen: ${trendText(hypothesis.novelty_status)}`, 'atlas-kicker'),
        element('h4', hypothesis.research_question),
        empty('Literature results are bounded metadata matches, not confirmation of novelty.'));
      const mve = hypothesis.mve ?? {};
      const fields = element('dl', undefined, 'atlas-research-fields');
      for (const [label, value] of [
        ['Evidence scope', asRows(hypothesis.release_unit_ids).map((id) => units.get(id) ?? id).join(', ')],
        ['Mechanism', hypothesis.mechanism],
        ['Engineering risks', asRows(hypothesis.engineering_risks).join('; ')],
        ['Minimal viable experiment', mve.intervention],
        ['Baseline', mve.baseline], ['Controlled conditions', asRows(mve.fixed_conditions).join('; ')],
        ['Metrics', asRows(mve.metrics).join(', ')], ['Falsification', mve.falsification_criterion],
      ]) fields.append(element('dt', label), element('dd', value || 'Not available'));
      card.append(fields);
      const papers = asRows(hypothesis.literature?.papers);
      if (papers.length) {
        const disclosure = element('details');
        disclosure.append(element('summary', 'Read related-work sources'), list(papers.map((p) => link(p.url, p.title || 'Open paper'))));
        card.append(disclosure);
      }
      return card;
    }
    function choose(category) {
      setPressed(categories, category);
      const found = usable.filter((row) => row.detector === category);
      result.replaceChildren(empty(diagnostics.detectors?.[category]?.interpretation || 'No reviewed inventory for this detector.'));
      if (!found.length) result.append(empty('No lead passed the available coverage checks. This is not evidence of absence.'));
      for (const gap of found) {
        const card = element('article', undefined, 'atlas-card');
        card.append(element('h3', asRows(gap.concept_ids).map((id) => concepts.get(id) ?? id).join(' / ')),
          element('p', gap.reason),
          empty(`N = ${new Set(asRows(gap.release_unit_ids)).size} referenced canonical ReleaseUnits · ${trendText(gap.status)}`),
          evidence([...asRows(gap.evidence_ids), ...(attached.get(gap.gap_id) ?? []).flatMap((h) => asRows(h.evidence_ids))]));
        for (const hypothesis of attached.get(gap.gap_id) ?? []) card.append(hypothesisCard(hypothesis));
        result.append(card);
      }
    }
    for (const [category, label] of Object.entries(detectorLabels)) {
      const b = button(label, () => choose(category));
      categories.set(category, b);
      controls.append(b);
    }
    choose(Object.keys(detectorLabels).find((key) => usable.some((row) => row.detector === key)) ?? Object.keys(detectorLabels)[0]);
  }

  async function start() {
    const [atlas, signalResult, trajectoryResult] = await Promise.all([
      fetchJSON('atlas/data.json'),
      fetchJSON('atlas/signals/crossing_watchlist.json'),
      fetchJSON('atlas/signals/concept_trajectories.json'),
    ]);
    const watchlist = signalResult?.schema_version === 1 ? signalResult : null;
    const trajectories = trajectoryResult?.schema_version === 1 &&
      (!watchlist || watchlist.as_of === trajectoryResult.as_of) ? trajectoryResult : null;
    const snapshot = lookup('radar-snapshot');
    if (!atlas?.metadata?.snapshot_sha256) {
      snapshot.textContent = 'No valid Observatory evidence snapshot available.';
      lookup('atlas-view').setAttribute('aria-busy', 'false');
      return;
    }
    const verified = new Map(asRows(atlas.evidence)
      .filter((row) => row.verified_in_source === true && typeof row.verbatim_quote === 'string' && row.verbatim_quote.trim())
      .map((row) => [row.evidence_id, row]));
    const evidenceDate = atlas.metadata.as_of ?? 'undated';
    snapshot.textContent = `Verified Observatory snapshot · ${evidenceDate} UTC · ${atlas.metadata.snapshot_sha256.slice(0, 12)} · ${verified.size} verified quotes` +
      (atlas.metadata.coverage?.pilot_only ? ' · partial evidence coverage' : '') +
      (watchlist ? ` · distinct public signals snapshot ${watchlist.as_of} UTC` : '');
    const showConcept = trajectoryRenderer(trajectories, asRows(atlas.taxonomy));
    renderMaturity(atlas, trajectories, verified, showConcept);
    renderWatchlist(watchlist, showConcept);
    renderGaps(atlas, verified);
    lookup('atlas-view').setAttribute('aria-busy', 'false');
  }
  start().catch(() => {
    lookup('radar-snapshot').textContent = 'The Observatory view could not load. The evidence and signal JSON files remain available below.';
    lookup('atlas-view').setAttribute('aria-busy', 'false');
  });
})();
