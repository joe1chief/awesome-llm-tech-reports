(() => {
  'use strict';

  const DOMAINS = {data: 'Data', algorithm: 'Algorithm', infrastructure: 'Infrastructure', evaluation: 'Evaluation'};
  const TYPES = {problem: 'Problem', mechanism: 'Mechanism', infra_component: 'Infrastructure component', eval_paradigm: 'Evaluation paradigm'};
  const RELATIONS = {adopts: 'Adopted', rejects_in_ablation: 'Ablated / Rejected', implements: 'Implements',
    co_occurs: 'Co-occurs', trained_on: 'Trained on', derived_from: 'Derived from', evaluated_on: 'Evaluated on',
    addresses: 'Addresses', baseline_compared: 'Baseline comparison', cited_only: 'Cited Only', not_disclosed: 'Not Disclosed'};
  const SEMANTIC = new Set(['adopts', 'rejects_in_ablation', 'implements', 'trained_on', 'derived_from', 'evaluated_on', 'addresses']);
  const EMPTY = 'No matching evidence in this snapshot. This does not establish non-adoption.';
  const NS = 'http://www.w3.org/2000/svg';
  const el = (tag, text, className) => {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (className) element.className = className;
    return element;
  };
  const svg = (tag, attrs, text) => {
    const element = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
    if (text != null) element.textContent = text;
    return element;
  };
  const index = (rows, key) => new Map((rows || []).map(row => [row[key], row]));
  const distinct = values => [...new Set(values.filter(Boolean))];
  const validMonth = month => typeof month === 'string' && /^\d{4}-(0[1-9]|1[0-2])$/.test(month);
  const monthOf = date => typeof date === 'string' && validMonth(date.slice(0, 7)) ? date.slice(0, 7) : '';
  const field = (label, control) => {
    const out = el('label', null, 'v22-star-field');
    control.setAttribute('aria-label', label);
    out.append(el('span', label), control);
    return out;
  };
  const select = entries => {
    const control = el('select');
    for (const [value, label] of entries) {
      const option = el('option', label);
      option.value = value;
      control.append(option);
    }
    return control;
  };
  const button = (text, action) => {
    const b = el('button', text);
    b.type = 'button';
    b.addEventListener('click', action);
    return b;
  };
  const locationOf = row => {
    const heading = Array.isArray(row.section_path) ? row.section_path.join(' › ') : '';
    const at = row.page_or_anchor;
    const location = Number.isInteger(at) ? `Page ${at}` : at;
    return [heading, location].filter(Boolean).join(' · ') || 'No locator recorded';
  };
  function safeSource(row, docs) {
    try {
      const url = new URL(row.source_url || docs.get(row.doc_id)?.url);
      if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return null;
      const pdf = /(?:^\/pdf\/|\.pdf$)/i.test(url.pathname);
      if (!url.hash && pdf && Number.isInteger(row.page_or_anchor) && row.page_or_anchor > 0) {
        url.hash = `page=${row.page_or_anchor}`;
      } else if (!url.hash && !pdf && typeof row.page_or_anchor === 'string' && /^#?[\w.:-]+$/.test(row.page_or_anchor)) {
        url.hash = row.page_or_anchor;
      }
      return url.href;
    } catch { return null; }
  }
  const quarterOf = month => `${month.slice(0, 4)} Q${Math.ceil(Number(month.slice(5)) / 3)}`;
  function monthBefore(month, offset) {
    const [year, m] = month.split('-').map(Number);
    return new Date(Date.UTC(year, m - 1 - offset, 1)).toISOString().slice(0, 7);
  }
  function quarters(earliest, latest) {
    if (!earliest || !latest || earliest >= latest) return [latest];
    const periods = [latest];
    for (let prev = 1; prev < 240; prev += 1) {
      const month = monthBefore(latest, prev);
      if (month < earliest) break;
      if (Number(month.slice(5)) % 3 === 0 && quarterOf(month) !== quarterOf(latest)) periods.unshift(month);
    }
    return periods;
  }

  function mount(root, data) {
    const theme = window.ARCHIVAL_TOKENS;
    if (!theme?.domains || !window.echarts) throw new Error('Archival chart engine not ready.');
    const graph = data.cooccurrence || {};
    const concepts = index(data.taxonomy, 'concept_id');
    const positions = index((graph.nodes || []).filter(node => Number.isFinite(node.x) && Number.isFinite(node.y)), 'concept_id');
    const releaseUnits = index(data.units, 'release_unit_id');
    const variants = index(data.variants, 'variant_id');
    const documents = index(data.documents, 'doc_id');
    const evidence = index((data.evidence || []).filter(row =>
      row.verified_in_source === true && typeof row.verbatim_quote === 'string' && row.verbatim_quote.trim()), 'evidence_id');
    const quoteRefs = ids => distinct(ids || []).map(id => evidence.get(id)).filter(Boolean);
    const datedProof = (quote, releaseId) => [monthOf(documents.get(quote.doc_id)?.published_date),
      monthOf(releaseUnits.get(releaseId)?.first_catalog_date)].filter(Boolean).sort().at(-1) || '';
    const facts = (data.facts || []).filter(row => row.concept_id && releaseUnits.has(row.release_unit_id) && quoteRefs(row.evidence_ids).length);
    const semantic = (data.technical_kg?.edges || []).filter(row => SEMANTIC.has(row.relation) && quoteRefs(row.evidence_ids).length);
    const co = (graph.edges || []).filter(row =>
      positions.has(row.source) && positions.has(row.target) && quoteRefs(row.evidence_ids).length);
    const latest = monthOf(data.metadata?.as_of || graph.as_of) || '';
    const dates = [...semantic.map(row => monthOf(row.month || row.observed_on)), ...co.map(row => row.first_seen_month)]
      .filter(validMonth).sort();
    const cuts = quarters(dates[0], latest);
    const name = id => concepts.get(id)?.canonical_name || positions.get(id)?.canonical_name || releaseUnits.get(id)?.name || id;
    const label = key => RELATIONS[key] || key;
    const beyond = (date, cutoff) => Boolean(cutoff && date && date <= cutoff);
    const rowRefs = (row, cutoff) => quoteRefs(row.evidence_ids).filter(q =>
      cutoff === latest || beyond(datedProof(q, row.release_unit_id), cutoff));
    const matchesTime = (row, cutoff) => cutoff === latest ||
      beyond(monthOf(row.month || row.observed_on), cutoff) && rowRefs(row, cutoff).length;
    const activeSemantic = cutoff => semantic.filter(row => matchesTime(row, cutoff));
    const activeCo = (cutoff, scope) => co.filter(row => row.scope === scope &&
      (cutoff === latest || beyond(row.last_seen_month, cutoff)));
    const color = key => theme.domains[key] || theme.ink.secondary;
    const relationColor = relation => ({adopts: theme.stances.adopted_production.color,
      rejects_in_ablation: theme.stances.ablated_rejected.color,
      implements: color('infrastructure'), co_occurs: theme.ink.muted})[relation] || theme.ink.secondary;
    const isCrossDomain = row => positions.has(row.source) && positions.has(row.target) &&
      positions.get(row.source).primary_domain !== positions.get(row.target).primary_domain;
    const controls = el('div', null, 'v22-star-controls');
    const layer = select([['technical', 'Layer 2: Verified Adoption'], ['co', 'Layer 1: Co-occurrence']]);
    const metric = select([['org', 'Unique Orgs'], ['unit', 'ReleaseUnits'], ['momentum', '6M Momentum']]);
    const domain = select([['', 'All domains'], ...Object.entries(DOMAINS)]);
    const type = select([['', 'All node types'], ...Object.entries(TYPES)]);
    const scope = select([['document', 'Document level'], ['section', 'Section level']]);
    const scopeField = field('Co-occurrence scope', scope);
    const query = el('input'); query.type = 'search'; query.placeholder = 'Name or alias';
    const cross = el('input'); cross.type = 'checkbox';
    const slider = el('input'); slider.type = 'range'; slider.min = '0'; slider.max = String(cuts.length - 1); slider.value = slider.max;
    slider.disabled = cuts.length < 2;
    const time = el('output');
    const timeField = field('Quarter through', slider);
    timeField.append(time);
    const summary = el('p', null, 'v22-star-scope');
    summary.setAttribute('role', 'status');
    const chartEl = el('div', null, 'v22-star-chart');
    chartEl.setAttribute('role', 'img');
    chartEl.setAttribute('aria-label', 'Fixed-coordinate technical star map. Keyboard-accessible concept and connection controls follow.');
    const play = button('Play quarters', () => {
      if (timer) { pause(); return; }
      if (Number(slider.value) >= cuts.length - 1) slider.value = '0';
      play.textContent = 'Pause quarters';
      paint();
      timer = window.setInterval(() => {
        slider.value = String(Number(slider.value) + 1);
        paint();
        if (slider.value === slider.max) pause();
      }, 1200);
    });
    play.disabled = cuts.length < 2;
    const legend = el('p', null, 'v22-star-legend');
    for (const [key, heading] of Object.entries(DOMAINS)) {
      const token = el('span', `● ${heading}`);
      token.style.color = color(key);
      legend.append(token, document.createTextNode('  '));
    }
    const relationLegend = el('p', null, 'v22-star-legend');
    for (const key of ['adopts', 'rejects_in_ablation', 'implements', 'co_occurs']) {
      const token = el('span', `${['rejects_in_ablation', 'co_occurs'].includes(key) ? '┄' : '─'} ${label(key)}`);
      token.style.color = relationColor(key);
      relationLegend.append(token, document.createTextNode('  '));
    }
    const list = el('details', null, 'v22-star-picker');
    const listBody = el('div', null, 'v22-star-list');
    list.append(el('summary', 'Browse concepts and connections with keyboard'), listBody);
    const note = el('p', 'Time slices are retrospective source/release-month projections, not what was known at the time. Undated links stay out of earlier quarters; a co-occurrence edge appears only when its last recorded month is included. Absence is not non-adoption.');
    const drawer = el('dialog', null, 'v22-star-drawer');
    drawer.setAttribute('aria-labelledby', 'v22-star-evidence-title');
    const panel = el('article');
    const close = button('Close evidence', () => drawer.close());
    drawer.append(close, panel);
    controls.append(field('Layer', layer), field('Node size', metric), field('Domain', domain), field('Node type', type),
      field('Search concepts', query), scopeField, field('Cross-domain links', cross), timeField, play);
    root.append(controls, legend, relationLegend, summary, chartEl, list, note, drawer);

    const chart = window.echarts.init(chartEl, window.ARCHIVAL_THEME_NAME || 'archival-observatory', {renderer: 'svg'});
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(() => chart.resize()) : null;
    observer?.observe(chartEl);
    if (!observer) window.addEventListener('resize', () => chart.resize());
    let current = null;
    let lastFocus = null;
    let timer = null;
    function pause() {
      window.clearInterval(timer);
      timer = null;
      play.textContent = 'Play quarters';
    }
    drawer.addEventListener('close', () => {
      if (lastFocus?.isConnected && !drawer.contains(lastFocus)) lastFocus.focus();
      else query.focus();
    });
    window.addEventListener('pagehide', pause);

    function labelsFor(id, visible, cutoff, layerName) {
      const ids = new Set();
      const orgs = new Set();
      const activeRows = visible.filter(row => [row.source, row.target, row.concept_id].includes(id));
      for (const row of activeRows) {
        if (layerName === 'co' || row.relation === 'adopts') {
          for (const unit of distinct([row.release_unit_id, ...(row.release_unit_ids || [])])) ids.add(unit);
          for (const org of distinct([row.org, ...(row.organizations || [])])) orgs.add(org);
        }
      }
      if (layerName === 'co' && !orgs.size) {
        for (const unit of ids) {
          const org = releaseUnits.get(unit)?.institution_id || releaseUnits.get(unit)?.publisher;
          if (org) orgs.add(org);
        }
      }
      const node = positions.get(id);
      const allCo = layerName === 'co' && cutoff === latest;
      const monthCoverage = Array.from({length: 6}, (_, i) => cutoff ? monthBefore(cutoff, 5 - i) : '');
      const hasWindow = monthCoverage.every(month => validMonth(month) && Object.hasOwn(graph.sampled_release_units_by_month || {}, month))
        && monthCoverage.some(month => (graph.sampled_release_units_by_month || {})[month] > 0);
      let momentum = null;
      if (hasWindow && layerName === 'technical') {
        const firstByUnit = new Map();
        for (const row of activeRows.filter(row => row.relation === 'adopts')) {
          const m = monthOf(row.month || row.observed_on);
          if (m && (!firstByUnit.has(row.release_unit_id) || firstByUnit.get(row.release_unit_id) > m)) {
            firstByUnit.set(row.release_unit_id, m);
          }
        }
        momentum = monthCoverage.reduce((sum, m, i) => sum +
          (i - 2.5) * [...firstByUnit.values()].filter(value => value === m).length, 0) / 17.5;
      }
      if (hasWindow && layerName === 'co' && allCo && Number.isFinite(node?.momentum_score)) momentum = node.momentum_score;
      return {org: allCo ? node.org_count ?? orgs.size : orgs.size, unit: allCo ? node.release_unit_count ?? ids.size : ids.size, momentum};
    }

    function plot(mapped, edges, metrics) {
      const unitIDs = distinct(edges.flatMap(row => [row.source, row.target]).filter(id => !positions.has(id))).sort();
      // Keep release labels in a separate deterministic register at the plate foot.
      const rows = Math.ceil(unitIDs.length / 12);
      const unitY = rows ? Math.min(0.25, 0.06 * rows) : 0;
      const points = new Map(mapped.map(node => [node.concept_id, [node.x, node.y * (1 - unitY)]]));
      const max = Math.max(1, ...mapped.map(node => Math.abs(metrics.get(node.concept_id)[metric.value] || 0)));
      unitIDs.forEach((id, i) => points.set(id, [(i % 12 + .5) / Math.min(12, unitIDs.length), 1 - unitY + .04 + Math.floor(i / 12) * (unitY / rows)]));
      const back = (params, api) => {
        const [x0, y0] = api.coord([0, 0]), [x1, y1] = api.coord([1, 1 - unitY]);
        const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        const radius = Math.min(x1 - x0, y1 - y0) / 2;
        const line = (x, y, u, v) => ({type: 'line', shape: {x1:x,y1:y,x2:u,y2:v}, style: {stroke: theme.ink.rule}});
        const labels = Object.keys(DOMAINS).map((k, i) => ({type: 'text', style: {
          x: (i % 2 ? cx : x0) + 7, y: (i < 2 ? y0 : cy) + 7, text: DOMAINS[k], fill: color(k),
          font: `10px ${theme.fonts.mono}`, textVerticalAlign: 'top'
        }}));
        return {type: 'group', silent: true, children: [
          ...[.38, .66, .94].map(k => ({type: 'circle', shape:{cx, cy, r:radius * k}, style:{fill:'none',stroke:theme.ink.ruleFaint}})),
          line(cx, y0, cx, y1), line(x0, cy, x1, cy), ...labels,
          ...(unitY ? [line(x0, y1, x1, y1), {type:'text', style:{x:x0 + 7,y:y1 + 2,
            text:'RELEASE UNIT REGISTER',fill:theme.ink.secondary,font:`8px ${theme.fonts.mono}`}}] : []),
        ]};
      };
      const drawn = edges.filter(row => points.has(row.source) && points.has(row.target));
      const highlightCross = layer.value === 'co' && cross.checked;
      const drawEdge = (params, api) => {
        const [x1, y1] = api.coord([api.value(0), api.value(1)]);
        const [x2, y2] = api.coord([api.value(2), api.value(3)]);
        const row = drawn[params.dataIndex];
        const flagged = highlightCross && isCrossDomain(row);
        const stroke = flagged ? color('data') : relationColor(row.relation);
        return {type: 'group', children: [
          {type: 'line', shape: {x1,y1,x2,y2}, style: {stroke:'transparent',lineWidth:12}},
          {type: 'line', silent: true, shape: {x1,y1,x2,y2},
            style: {stroke, opacity: highlightCross && !flagged ? .24 : .68, lineWidth: flagged ? 2.2 : 1.2,
              lineDash: row.relation === 'rejects_in_ablation' || row.relation === 'co_occurs' ? [4, 3] : undefined}},
        ]};
      };
      const dataPoints = mapped.map(node => {
        const key = node.concept_id;
        const info = metrics.get(key);
        const value = info[metric.value];
        return {name: name(key), itemStyle: {color: color(node.primary_domain), borderColor: theme.ink.paperElevated,
          borderWidth: 1.6, borderType: value < 0 ? 'dashed' : 'solid'},
          value: points.get(key), symbolSize: value == null ? 11 : 12 + 14 * Math.sqrt(Math.abs(value) / max),
          metricText: value == null ? 'No measured coverage' : metric.value === 'momentum' ? String(Number(value.toFixed(2))) : String(value),
          conceptId: key};
      });
      chart.setOption({
        animation: false,
        grid: {top: 12, left: 10, right: 10, bottom: 12},
        xAxis: {min: 0, max: 1, show: false},
        yAxis: {min: 0, max: 1, inverse: true, show: false},
        tooltip: {trigger: 'item', renderMode: 'richText', confine: true, formatter: p => p.seriesId === 'stars'
          ? `${p.name} · ${p.data.metricText}` : p.name},
        series: [
          {id:'grid',type:'custom', silent:true, renderItem:back, data:[[0,0]],z:0},
          {id:'relations',type:'custom',renderItem:drawEdge,z:1, data:drawn.map(row => ({name:`${name(row.source)} → ${name(row.target)} · ${label(row.relation)}`,
            edge:row, value:[...points.get(row.source), ...points.get(row.target)]}))},
          {id:'stars',type:'scatter',z:2, data:dataPoints,
            label:{show: mapped.length <= 12 && chartEl.clientWidth >= 620, position:'top', formatter:'{b}',
              fontFamily:theme.fonts.mono,fontSize:10,color:theme.ink.primary}, labelLayout:{hideOverlap:true}},
          {id:'release-units',type:'scatter',z:2,symbol:'diamond',symbolSize:9,
            itemStyle:{color:theme.ink.secondary},data:unitIDs.map(id => ({name:name(id),unitId:id,value:points.get(id)}))},
        ],
      }, {notMerge:true});
    }

    chart.on('click', p => {
      if (p.seriesId === 'stars') show('concept', p.data.conceptId);
      if (p.seriesId === 'relations') show('edge', p.data.edge);
      if (p.seriesId === 'release-units') show('unit', p.data.unitId);
    });
    function makeQuotes(rows) {
      const container = el('div');
      if (!rows.length) container.append(el('p', EMPTY));
      for (const row of rows) {
        const card = el('article', null, 'v22-star-evidence');
        card.append(el('p', locationOf(row), 'kicker'), el('blockquote', row.verbatim_quote));
        const href = safeSource(row, documents);
        if (href) {
          const a = el('a', 'Read source document');
          a.href = href;
          card.append(a);
        }
        card.append(el('small', row.human_reviewed ? 'Human-reviewed' : 'Quote verified against source; not human-reviewed'));
        container.append(card);
      }
      return container;
    }

    function ego(id, neighbors) {
      const peers = distinct(neighbors.map(row => row.source === id ? row.target : row.source))
        .sort((a, b) => name(a).localeCompare(name(b)));
      const view = svg('svg', {viewBox:'0 0 420 230', width:'100%', role:'img',
        'aria-label':`One-hop local network for ${name(id)}`,class:'v22-star-ego'});
      const center = [210,115];
      const drawn = peers.slice(0, 14);
      const points = new Map(drawn.map((p, i) => {
        const a = 2 * Math.PI * i / drawn.length - Math.PI / 2;
        return [p, [center[0] + 155 * Math.cos(a), center[1] + 81 * Math.sin(a)]];
      }));
      for (const row of neighbors) {
        const peer = row.source === id ? row.target : row.source;
        if (!points.has(peer)) continue;
        const [x2,y2] = points.get(peer);
        const style = {x1:center[0],y1:center[1],x2,y2,stroke:relationColor(row.relation),'stroke-width':1.5};
        if (['co_occurs','rejects_in_ablation'].includes(row.relation)) style['stroke-dasharray'] = '4 3';
        const mark = svg('line', style);
        mark.append(svg('title', {}, `${name(peer)} · ${label(row.relation)}`));
        view.append(mark);
      }
      view.append(svg('circle',{cx:center[0],cy:center[1],r:10,fill:color(positions.get(id)?.primary_domain)}));
      for (const [peer,[cx,cy]] of points) {
        const mark = svg('g', {});
        mark.append(svg('circle',{cx,cy,r:6,fill:color(positions.get(peer)?.primary_domain)}),
          svg('title', {}, name(peer)));
        view.append(mark);
      }
      const group = el('section');
      group.append(el('h3','One-hop evidence network'), view);
      if (!neighbors.length) group.append(el('p', EMPTY));
      else {
        const links = el('ul');
        for (const row of neighbors) {
          const other = row.source === id ? row.target : row.source;
          const item = el('li');
          item.append(button(`${name(other)} · ${label(row.relation)}`, () => show('edge', row)));
          links.append(item);
        }
        group.append(links);
      }
      if (peers.length > drawn.length) group.append(el('p', `${peers.length - drawn.length} additional neighbors are listed but not drawn.`));
      return group;
    }

    function unitEvidence(id, stance, edges, cutoff) {
      const section = el('section');
      section.append(el('h3', label(stance)));
      const grouped = new Map();
      if (stance === 'adopts' || stance === 'rejects_in_ablation') {
        for (const row of edges) {
          if ((row.concept_id !== id && row.source !== id && row.target !== id) || row.relation !== stance || !row.release_unit_id) continue;
          if (!grouped.has(row.release_unit_id)) grouped.set(row.release_unit_id, []);
          grouped.get(row.release_unit_id).push(row);
        }
      } else {
        for (const row of facts.filter(row => row.concept_id === id && row.stance === stance && rowRefs(row, cutoff).length)) {
          if (!grouped.has(row.release_unit_id)) grouped.set(row.release_unit_id, []);
          grouped.get(row.release_unit_id).push(row);
        }
      }
      for (const [releaseId, rows] of grouped) {
        const group = el('details');
        const names = distinct(rows.flatMap(row => row.variant_ids || [row.variant_id])).map(id => variants.get(id)?.name || id);
        group.append(el('summary', `${name(releaseId)} · ${releaseUnits.get(releaseId)?.publisher || 'Organization not recorded'}`));
        group.append(el('p', rows.some(row => row.release_scoped) ? 'Release-scoped evidence' :
          names.length ? `Variant scope: ${names.join(', ')}` : 'Scope not specified'));
        const ids = distinct(rows.flatMap(row => rowRefs(row, cutoff).map(q => q.evidence_id)));
        group.append(makeQuotes(quoteRefs(ids)));
        section.append(group);
      }
      if (!grouped.size) section.append(el('p', EMPTY));
      return section;
    }

    function nodeSummary(id) {
      const item = concepts.get(id) || positions.get(id);
      if (!item) return [];
      return [el('p', `${(item.domains || []).map(d => DOMAINS[d] || d).join(' / ')} · ${TYPES[item.node_type] || item.node_type || 'Type not recorded'}`, 'kicker'),
        el('p', item.definition || 'Definition: Not Disclosed'),
        el('p', `Aliases: ${item.aliases?.join(', ') || 'Not Disclosed'}`)];
    }
    function show(kind, value, trigger) {
      pause();
      const {cutoff, semanticRows, coRows} = current;
      const edge = kind === 'edge' ? value : null;
      const id = edge ? (concepts.has(edge.target) ? edge.target : edge.source) : value;
      const title = el('h2', edge ? `${name(edge.source)} ↔ ${name(edge.target)}` : name(value));
      title.id = 'v22-star-evidence-title';
      title.tabIndex = -1;
      if (!drawer.open) lastFocus = trigger || document.activeElement;
      panel.replaceChildren(title);
      if (edge) {
        panel.append(el('p', `${label(edge.relation)} · ${edge.scope || 'evidence-grounded semantic edge'}`, 'kicker'),
          makeQuotes(edge.relation === 'co_occurs' ? quoteRefs(edge.evidence_ids) : rowRefs(edge, cutoff)));
        const action = el('p');
        for (const endpoint of distinct([edge.source, edge.target]).filter(x => concepts.has(x) || positions.has(x))) {
          action.append(button(`Explore ${name(endpoint)}`, () => show('concept', endpoint)), document.createTextNode(' '));
        }
        panel.append(action);
      }
      panel.append(...nodeSummary(id));
      const neighbors = [...semanticRows, ...coRows].filter(row => row.source === id || row.target === id);
      panel.append(ego(id, neighbors));
      if (kind === 'unit') {
        for (const row of semanticRows.filter(row => row.release_unit_id === id)) {
          const group = el('details');
          group.append(el('summary', `${label(row.relation)} · ${name(row.concept_id || row.target)}`), makeQuotes(rowRefs(row, cutoff)));
          panel.append(group);
        }
      } else {
        panel.append(unitEvidence(id, 'adopts', semanticRows, cutoff), unitEvidence(id, 'rejects_in_ablation', semanticRows, cutoff));
        for (const stance of ['cited_only', 'baseline_compared', 'not_disclosed']) {
          if (facts.some(row => row.concept_id === id && row.stance === stance && rowRefs(row, cutoff).length)) {
            panel.append(unitEvidence(id, stance, semanticRows, cutoff));
          }
        }
      }
      if (!drawer.open) drawer.showModal();
      drawer.scrollTop = 0;
      title.focus();
    }

    function paint() {
      const cutoff = cuts[Number(slider.value)];
      const timelabel = cutoff ? `${quarterOf(cutoff)} · through ${cutoff}` : 'Date not recorded';
      time.value = timelabel;
      slider.setAttribute('aria-valuetext', timelabel);
      scopeField.hidden = layer.value !== 'co';
      scopeField.style.display = scopeField.hidden ? 'none' : '';
      cross.disabled = layer.value !== 'co';
      const semanticRows = activeSemantic(cutoff);
      const coRows = activeCo(cutoff, scope.value).map(row => ({...row, relation:'co_occurs'}));
      const sourceEdges = layer.value === 'technical' ? semanticRows : coRows;
      const known = new Set(sourceEdges.flatMap(row => [row.source, row.target, row.concept_id]));
      const needle = query.value.trim().toLocaleLowerCase();
      const filtered = [...positions.values()].filter(node => {
        if (!known.has(node.concept_id) && !(layer.value === 'co' && cutoff === latest)) return false;
        const item = concepts.get(node.concept_id) || node;
        return (!domain.value || item.domains?.includes(domain.value)) && (!type.value || item.node_type === type.value)
          && (!needle || [item.canonical_name, item.concept_id, ...(item.aliases || [])].join(' ').toLocaleLowerCase().includes(needle));
      });
      const metrics = new Map(filtered.map(node => [node.concept_id, labelsFor(node.concept_id, sourceEdges, cutoff, layer.value)]));
      filtered.sort((a,b) => Math.abs(metrics.get(b.concept_id)[metric.value] || 0) -
        Math.abs(metrics.get(a.concept_id)[metric.value] || 0) || name(a.concept_id).localeCompare(name(b.concept_id)));
      const mapped = filtered.slice(0, 70);
      const shown = new Set(mapped.map(node => node.concept_id));
      const links = sourceEdges.filter(row =>
        (shown.has(row.source) || !positions.has(row.source)) && (shown.has(row.target) || !positions.has(row.target))
        && (shown.has(row.source) || shown.has(row.target))).sort((a,b) =>
          (b.release_unit_count || 0) - (a.release_unit_count || 0) || String(a.edge_id).localeCompare(String(b.edge_id)));
      const drawn = links.slice(0, 60);
      const coverage = data.metadata?.coverage || {};
      const total = coverage.eligible_release_units || releaseUnits.size;
      const evidenceUnits = coverage.release_units_with_graph_quote;
      const undisclosed = Number.isFinite(evidenceUnits) && total > 0
        ? `; ${total - evidenceUnits}/${total} not covered by graph-quoted evidence (${((total - evidenceUnits) / total * 100).toFixed(1)}%)` : '';
      const detail = metric.value === 'momentum' && mapped.every(row => metrics.get(row.concept_id).momentum == null)
        ? ' Six-month coverage is insufficient for a momentum size; neutral-size marks are shown.' : '';
      summary.textContent = `${mapped.length}/${filtered.length} mapped concepts · ${drawn.length}/${links.length} links · ${timelabel}. Snapshot denominator N = ${total} ReleaseUnits${undisclosed}.${detail}`;
      current = {cutoff, semanticRows, coRows};
      plot(mapped, drawn, metrics);
      const keyboardNodes = [];
      for (const row of mapped) keyboardNodes.push(button(name(row.concept_id), e => show('concept', row.concept_id, e.currentTarget)));
      for (const row of drawn) keyboardNodes.push(button(`${name(row.source)} ↔ ${name(row.target)} · ${label(row.relation)}`, e => show('edge', row, e.currentTarget)));
      if (!keyboardNodes.length) keyboardNodes.push(el('p', EMPTY));
      listBody.replaceChildren(...keyboardNodes);
    }
    for (const control of [layer, metric, domain, type, scope, query, cross, slider]) {
      control.addEventListener(control === query || control === slider ? 'input' : 'change', () => { pause(); paint(); });
    }
    paint();
  }

  const root = document.getElementById('v22-star');
  if (root) {
    fetch(new URL('atlas/data.json', document.baseURI)).then(response => {
      if (!response.ok) throw new Error('Verified snapshot unavailable.');
      return response.json();
    }).then(data => mount(root, data)).catch(() => {
      const status = el('p', 'The concept plate is unavailable. You can still open the verified snapshot data.');
      const source = el('a', 'Open snapshot JSON');
      source.href = 'atlas/data.json';
      root.replaceChildren(status, source);
    });
  }
})();
