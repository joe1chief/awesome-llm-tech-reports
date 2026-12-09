import {crossingTrajectory} from './crossing.js';

/* Observatory plates. No layout simulation or inferred lifecycle events. */
const SV = 'http://www.w3.org/2000/svg';
const DOMAINS = {
    data: ['Data', '--accent-terracotta'],
    algorithm: ['Algorithm', '--accent-cobalt'],
    infrastructure: ['Infrastructure', '--accent-steel'],
    evaluation: ['Evaluation', '--accent-plum'],
};
const TYPES = {
    problem: 'Problem', mechanism: 'Mechanism', infra_component: 'Infrastructure component',
    eval_paradigm: 'Evaluation paradigm',
};
const NO_FIELD = 'Not Disclosed';
const NO_EVIDENCE = 'No matching evidence in this snapshot. This is not evidence of non-adoption.';
const newNode = (tag, value, klass) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    if (klass) node.className = klass;
    return node;
};
const svgEl = (tag, attrs = {}, value) => {
    const node = document.createElementNS(SV, tag);
    for (const [key, data] of Object.entries(attrs)) node.setAttribute(key, data);
    if (value !== undefined) node.textContent = value;
    return node;
};
const idx = (rows, key) => new Map((rows || []).map(row => [row[key], row]));
const unique = values => [...new Set(values)];
const monthsAgo = (month, offset) => {
    const [yr, mo] = month.split('-').map(Number);
    const date = new Date(Date.UTC(yr, mo - 1 - offset, 1));
    return date.toISOString().slice(0, 7);
};
const slope = values => values.reduce((sum, value, i) => sum + (i - 2.5) * value, 0) / 17.5;
const labelType = value => TYPES[value] || value || NO_FIELD;
const elGroup = (title, info) => {
    const group = newNode('section', undefined, 'p4-group');
    group.append(newNode('h3', title));
    if (info) group.append(newNode('p', info, 'muted'));
    return group;
};
const button = (label, callback) => {
    const b = newNode('button', label); b.type = 'button'; b.addEventListener('click', callback);
    return b;
};
const labeled = (title, widget) => {
    const label = newNode('label', undefined, 'p4-field');
    label.append(newNode('span', title), widget);
    return label;
};
const select = choices => {
    const widget = newNode('select');
    for (const [value, text] of choices) {
        const option = newNode('option', text); option.value = value; widget.append(option);
    }
    return widget;
};
const exactQuoteLabel = (row) => {
    const location = Array.isArray(row.section_path) ? row.section_path.join(' › ') : '';
    const page = row.page_or_anchor === null || row.page_or_anchor === undefined ? '' :
        (typeof row.page_or_anchor === 'number' ? `page ${row.page_or_anchor}` : String(row.page_or_anchor));
    return [location, page].filter(Boolean).join(' · ') || 'Locator not recorded';
};
function citeURL(row, documents) {
    try {
        const url = new URL(row.source_url || documents.get(row.doc_id)?.url);
        if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
        if (url.username || url.password) return null;
        if (!url.hash && Number.isInteger(row.page_or_anchor) && row.page_or_anchor > 0 &&
                /(?:^\/pdf\/|\.pdf$)/i.test(url.pathname)) url.hash = `page=${row.page_or_anchor}`;
        if (!url.hash && typeof row.page_or_anchor === 'string' && /^#?[\w.-]+$/.test(row.page_or_anchor) &&
                !/(?:^\/pdf\/|\.pdf$)/i.test(url.pathname)) url.hash = row.page_or_anchor;
        return url.href;
    } catch { return null; }
}
function quotes(parent, evidenceIds, evidence, documents) {
    const rows = unique(evidenceIds).map(id => evidence.get(id)).filter(Boolean);
    if (!rows.length) { parent.append(newNode('p', NO_EVIDENCE, 'muted')); return; }
    for (const row of rows) {
        const card = newNode('article', undefined, 'p4-quote');
        card.append(newNode('p', exactQuoteLabel(row), 'kicker'), newNode('blockquote', row.verbatim_quote));
        const source = citeURL(row, documents);
        if (source) {
            const link = newNode('a', 'Read source document'); link.href = source; card.append(link);
        }
        card.append(newNode('small', ` ${row.human_reviewed ? 'Human-reviewed' : 'Quote matched; not human-reviewed'}`));
        parent.append(card);
    }
}
function focusableMark(element, label, action) {
    element.setAttribute('role', 'button');
    element.setAttribute('tabindex', '0');
    element.setAttribute('aria-label', label);
    element.style.cursor = 'pointer';
    element.addEventListener('click', () => action(element));
    element.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            action(element);
        }
    });
    return element;
}
function evidenceDate(row, unit, documents) {
    if (!row) return '';
    const known = [documents.get(row.doc_id)?.published_date, unit?.first_catalog_date].filter(Boolean);
    return known.map(x => x.slice(0, 7)).sort().at(-1) || '';
}
function unitsForFacts(parent, heading, facts, units, variants) {
    const group = elGroup(heading);
    const list = newNode('ul');
    const byUnit = new Map();
    for (const fact of facts) {
        if (!byUnit.has(fact.release_unit_id)) byUnit.set(fact.release_unit_id, []);
        byUnit.get(fact.release_unit_id).push(fact);
    }
    for (const [id, rows] of byUnit) {
        const unit = units.get(id);
        const known = unique(rows.flatMap(fact => fact.variant_ids || [])).map(id => variants.get(id)?.name || id);
        const scope = rows.some(row => row.release_scoped) ? 'Release-scoped evidence' :
            known.length ? `Variant-scoped: ${known.join(', ')}` : 'Scope not disclosed';
        list.append(newNode('li', `${unit?.name || id} · ${unit?.publisher || rows[0].org || NO_FIELD} · ${scope}`));
    }
    group.append(list.childElementCount ? list : newNode('p', NO_EVIDENCE, 'muted'));
    parent.append(group);
}
function factInMonth(fact, cutoff) {
    const date = fact.month || fact.observed_on?.slice(0, 7);
    return date && date <= cutoff;
}
function coIncludes(edge, cutoff) {
    return edge.last_seen_month && edge.last_seen_month <= cutoff;
}
function getState(data) {
    const graph = data.cooccurrence;
    const dictionary = idx(data.taxonomy, 'concept_id');
    const nodes = idx(graph.nodes.filter(x => Number.isFinite(x.x) && Number.isFinite(x.y)), 'concept_id');
    return {
        graph, dictionary, nodes, units: idx(data.units, 'release_unit_id'), variants: idx(data.variants, 'variant_id'),
        documents: idx(data.documents, 'doc_id'),
        evidence: idx((data.evidence || []).filter(row => row.verified_in_source === true), 'evidence_id'),
        edges: graph.edges.filter(edge => nodes.has(edge.source) && nodes.has(edge.target)),
        facts: data.technical_kg.edges,
        name: id => dictionary.get(id)?.canonical_name || nodes.get(id)?.canonical_name || id,
    };
}

function smallEgo(center, edges, nodeMap, hops, choose) {
    const distances = new Map([[center, 0]]);
    const weight = new Map();
    for (let depth = 0; depth < hops; depth++) {
        for (const edge of edges) {
            for (const [from, to] of [[edge.source, edge.target], [edge.target, edge.source]]) {
                if (distances.get(from) !== depth) continue;
                if (!distances.has(to)) distances.set(to, depth + 1);
                weight.set(to, Math.max(weight.get(to) || 0, edge.release_unit_count || 0));
            }
        }
    }
    const svg = svgEl('svg', {viewBox: '0 0 400 250', width: '100%', class: 'p4-ego',
        role: 'group', 'aria-label': `Local map, at most ${hops} hops`});
    const positions = new Map([[center, [200, 125]]]);
    const maximize = 7;
    for (let depth = 1; depth <= hops; depth++) {
        const layer = [...distances].filter(([, d]) => d === depth)
            .map(([id]) => id).sort((a,b) => (weight.get(b) || 0) - (weight.get(a) || 0) || a.localeCompare(b))
            .slice(0, maximize);
        layer.forEach((id, index) => {
            const theta = index / layer.length * 2 * Math.PI - Math.PI / 2 + (depth === 2 ? .32 : 0);
            positions.set(id, [200 + Math.cos(theta) * (depth === 1 ? 81 : 153),
                125 + Math.sin(theta) * (depth === 1 ? 58 : 100)]);
        });
    }
    for (const edge of edges) {
        if (!positions.has(edge.source) || !positions.has(edge.target)) continue;
        const [x1,y1] = positions.get(edge.source), [x2,y2] = positions.get(edge.target);
        svg.append(svgEl('line', {x1,y1,x2,y2,stroke:'var(--ink-muted)',opacity:'.5'}));
    }
    for (const [id, [cx,cy]] of positions) {
        const node = nodeMap.get(id);
        const name = node?.canonical_name || id;
        const el = svgEl('g');
        el.append(svgEl('circle', {cx,cy,r: id === center ? 10 : 7,fill:
            `var(${DOMAINS[node?.primary_domain]?.[1] || '--accent-cobalt'})`}),
        svgEl('title', {}, name));
        if (id === center) el.append(svgEl('text',{x:cx,y:cy+23,'text-anchor':'middle',fill:'var(--ink-primary)',
            'font-size':12}, name));
        svg.append(focusableMark(el, name, mark => choose(id, mark)));
    }
    const omitted = distances.size - positions.size;
    return [svg, omitted ? newNode('p', `${omitted} additional neighbors omitted from the local drawing.`, 'muted') :
        newNode('small', 'Co-occurrence links; not causal relationships.')];
}

export function landscape(root, data) {
    const {graph, dictionary, edges, nodes, facts, units, documents, variants, evidence, name} = getState(data);
    const latest = graph.as_of.slice(0, 7);
    const dated = [...edges.map(edge => edge.first_seen_month),
        ...facts.filter(fact => nodes.has(fact.concept_id)).map(fact => fact.month), ...graph.period].filter(Boolean).sort();
    const earliest = dated[0] || latest;
    const timeline = [];
    for (let cursor = latest; cursor >= earliest && timeline.length < 240; cursor = monthsAgo(cursor, 1)) timeline.unshift(cursor);

    const form = newNode('div', undefined, 'p4-controls');
    const query = newNode('input'); query.type = 'search'; query.placeholder = 'Name or alias, e.g. MoE';
    const domain = select([['', 'All domains'], ...Object.entries(DOMAINS).map(([id,[label]]) => [id,label])]);
    const type = select([['', 'All node types'], ...Object.entries(TYPES)]);
    const metric = select([['org','Adopting organizations'], ['unit','ReleaseUnit coverage'], ['growth','Adoption momentum']]);
    const scope = select([['document','Document co-occurrence'], ['section','Section co-occurrence']]);
    const cross = newNode('input'); cross.type = 'checkbox';
    const slider = newNode('input'); slider.type = 'range';
    slider.min = '0'; slider.max = String(timeline.length - 1); slider.value = slider.max;
    slider.disabled = timeline.length < 2;
    const monthLabel = newNode('output', latest, 'p4-date');
    const monthControl = labeled('Through month', slider); monthControl.append(monthLabel);
    form.append(labeled('Search concepts', query), labeled('Domain', domain), labeled('Node type', type),
        labeled('Marker size', metric), labeled('Edge scope', scope), monthControl, labeled('Highlight cross-domain links', cross));
    const summary = newNode('p', '', 'muted'); summary.setAttribute('aria-live', 'polite');
    const atlas = newNode('div', undefined, 'p4-layout');
    const primary = newNode('div', undefined, 'p4-chart');
    const panel = newNode('aside', undefined, 'p4-panel');
    panel.setAttribute('aria-label', 'Selection and underlying evidence');
    const list = newNode('details', undefined, 'p4-concept-list');
    atlas.append(primary, panel);
    root.append(newNode('p', 'Deterministic coordinates are based on source-quoted co-occurrence. Select a concept or link to trace its evidence.', 'muted'),
        form, summary, atlas, list, newNode('small', 'Time slices are retrospective release and source-month projections, not claims about what was known then. A whole edge appears only once its latest recorded month is included. Marker sizes describe this corpus, not industry prevalence.'));
    let selection = null, lastFocus = null, rendered = null;
    let hopLimit = 1;
    const paintSelection = (next, focus) => {
        selection = next;
        if (focus && !focus.closest('.p4-panel')) lastFocus = focus;
        rerenderPanel(Boolean(focus));
        primary.querySelectorAll('[data-selection]').forEach(el => {
            const pressed = el.dataset.selection === selection?.id;
            el.setAttribute('aria-pressed', String(pressed));
            el.classList.toggle('p4-selected', pressed);
        });
    };
    const selectedFacts = (id, cutoff) => facts.filter(fact => fact.concept_id === id && factInMonth(fact, cutoff));
    const sliceFactRefs = (fact, cutoff) => (fact.evidence_ids || []).filter(id => {
        if (cutoff === latest) return true;
        const date = evidenceDate(evidence.get(id), units.get(fact.release_unit_id), documents);
        return date && date <= cutoff;
    });
    function localNetwork(id, visibleEdges) {
        const box = elGroup('Local co-occurrence');
        const hops = select([['1','One hop'], ['2','Two hops']]); hops.value = String(hopLimit);
        hops.addEventListener('change', () => {
            hopLimit = Number(hops.value); rerenderPanel();
            panel.querySelector('select')?.focus();
        });
        const pick = (picked, mark) => paintSelection({kind:'node', id:picked}, mark);
        box.append(labeled('Neighborhood depth', hops), ...smallEgo(id, visibleEdges, nodes, hopLimit, pick));
        return box;
    }
    function rerenderPanel(moveFocus = false) {
        panel.replaceChildren();
        if (!selection || !rendered) {
            panel.append(newNode('h3', 'Reading the plate'), newNode('p', 'Choose a star or a connecting line. Definitions, the local network and checked quotations appear here.', 'muted'));
            return;
        }
        const heading = newNode('h3', selection.kind === 'node' ? name(selection.id) :
            `${name(selection.row.source)} ↔ ${name(selection.row.target)}`);
        heading.tabIndex = -1;
        const close = button('Clear selection', () => {
            paintSelection(null);
            if (lastFocus?.isConnected) lastFocus.focus();
            else query.focus();
        });
        panel.append(heading, close);
        const {cutoff, visibleEdges} = rendered;
        if (selection.kind === 'edge') {
            const edge = selection.row;
            panel.append(newNode('p', `${edge.scope === 'section' ? 'Shared section' : 'Shared document'} · ${edge.release_unit_count} release units · ${edge.org_count} organizations`),
                newNode('p', `Observed source months: ${edge.first_seen_month} through ${edge.last_seen_month}`, 'muted'));
            const group = elGroup('Source quotations', 'Text co-occurrence, not an adoption or causal edge.');
            quotes(group, edge.evidence_ids, evidence, documents);
            panel.append(group);
            panel.append(localNetwork(edge.source, visibleEdges));
            const pair = elGroup('Compare the linked concepts', 'Adoption lists refer to each concept, not the co-occurrence itself.');
            for (const id of [edge.source, edge.target]) {
                const item = elGroup(name(id), dictionary.get(id)?.definition || `Definition: ${NO_FIELD}`);
                item.append(newNode('p', `Aliases: ${dictionary.get(id)?.aliases?.join(', ') || NO_FIELD}`, 'muted'),
                    button('Open concept and local network', event => pickNode(id, event.currentTarget)));
                const selected = selectedFacts(id, cutoff);
                unitsForFacts(item, 'Production adoption', selected.filter(fact => fact.relation === 'adopts'),
                    units, variants);
                unitsForFacts(item, 'Rejected in ablation', selected.filter(fact => fact.relation === 'rejects_in_ablation'),
                    units, variants);
                pair.append(item);
            }
            panel.append(pair);
        } else {
            const {id} = selection;
            const concept = dictionary.get(id) || nodes.get(id);
            const labels = (concept.domains || []).map(key => DOMAINS[key]?.[0] || key);
            panel.append(newNode('p', `${labels.join(' / ')} · ${labelType(concept.node_type)}`, 'kicker'),
                newNode('p', concept.definition || `Definition: ${NO_FIELD}`),
                newNode('p', `Aliases: ${concept.aliases?.join(', ') || NO_FIELD}`, 'muted'));
            if (nodes.has(id)) panel.append(localNetwork(id, visibleEdges));
            crossingTrajectory(panel, data.signals?.trajectories, id, {allowLatest: cutoff === latest});
            const observations = selectedFacts(id, cutoff);
            unitsForFacts(panel, 'Production adoption', observations.filter(fact => fact.relation === 'adopts'),
                units, variants);
            unitsForFacts(panel, 'Rejected in ablation', observations.filter(fact => fact.relation === 'rejects_in_ablation'),
                units, variants);
            const group = elGroup('Source quotations');
            const nodeRefs = nodes.get(id)?.evidence_ids || [];
            const coRefs = cutoff === latest ? nodeRefs :
                visibleEdges.filter(edge => edge.source === id || edge.target === id)
                    .flatMap(edge => edge.evidence_ids).filter(ref => nodeRefs.includes(ref));
            quotes(group, [...coRefs, ...observations.flatMap(fact => sliceFactRefs(fact, cutoff))], evidence, documents);
            panel.append(group);
        }
        if (moveFocus) heading.focus({preventScroll: !matchMedia("(max-width: 760px)").matches});
    }
    panel.addEventListener('keydown', event => {
        if (event.key === 'Escape' && selection) {
            paintSelection(null);
            (lastFocus?.isConnected ? lastFocus : query).focus();
        }
    });
    const pickNode = (id, mark) => paintSelection({kind:'node', id}, mark);
    const pickEdge = (edge, mark) => paintSelection({kind:'edge', id:edge.edge_id, row:edge}, mark);

    function render() {
        const cutoff = timeline[Number(slider.value)];
        monthLabel.value = cutoff;
        monthLabel.textContent = cutoff;
        slider.setAttribute('aria-valuetext', cutoff);
        const needle = query.value.trim().toLocaleLowerCase();
        const exposes = concept => (!domain.value || concept.domains.includes(domain.value)) &&
            (!type.value || concept.node_type === type.value) &&
            (!needle || [concept.canonical_name, ...(concept.aliases || []), concept.concept_id].join(' ').toLocaleLowerCase().includes(needle));
        const candidates = edges.filter(edge => edge.scope === scope.value && coIncludes(edge, cutoff));
        const previousCoverage = new Map();
        for (const row of candidates) {
            for (const id of [row.source, row.target]) {
                if (!previousCoverage.has(id)) previousCoverage.set(id, new Set());
                for (const unit of row.release_unit_ids) previousCoverage.get(id).add(unit);
            }
        }
        const catalogNodes = [...nodes.values()].filter(node => exposes(dictionary.get(node.concept_id) || node))
            .map(node => {
                const id = node.concept_id;
                const adopts = selectedFacts(id, cutoff).filter(fact => fact.relation === 'adopts');
                const coverage = previousCoverage.get(id) || new Set();
                adopts.forEach(fact => coverage.add(fact.release_unit_id));
                const distinct = new Map();
                for (const fact of adopts) {
                    const month = fact.month || fact.observed_on.slice(0, 7);
                    if (!distinct.has(fact.release_unit_id) || distinct.get(fact.release_unit_id) > month) {
                        distinct.set(fact.release_unit_id, month);
                    }
                }
                const run = Array.from({length: 6}, (_, i) => {
                    const month = monthsAgo(cutoff, 5-i);
                    return [...distinct.values()].filter(date => date === month).length;
                });
                return {node, org: unique(adopts.map(fact => fact.org || units.get(fact.release_unit_id)?.publisher)
                    .filter(Boolean)).length, unit: cutoff === latest ? node.release_unit_count : coverage.size,
                growth: slope(run), eligible: cutoff === latest || coverage.size > 0 || selectedFacts(id, cutoff).length > 0};
            }).filter(row => row.eligible)
            .sort((a,b) => Math.abs(b[metric.value]) - Math.abs(a[metric.value]) ||
                a.node.concept_id.localeCompare(b.node.concept_id));
        const drawn = catalogNodes.slice(0, 70);
        const ids = new Set(drawn.map(row => row.node.concept_id));
        const visibleEdges = candidates.filter(edge => ids.has(edge.source) && ids.has(edge.target));
        const drawnEdges = [...visibleEdges].sort((a,b) => b.release_unit_count - a.release_unit_count ||
            a.edge_id.localeCompare(b.edge_id)).slice(0, 42);
        if (selection?.kind === 'edge' && !visibleEdges.some(edge => edge.edge_id === selection.id)) selection = null;
        if (selection?.kind === 'node' && nodes.has(selection.id) && !ids.has(selection.id)) selection = null;
        rendered = {cutoff, visibleEdges};
        const sizeof = metric.value === 'growth' ?
            'Size is the absolute six-month slope of first observed adopting ReleaseUnits; a dashed outline denotes decline.' :
            metric.value === 'org' ? 'Size is the count of distinct source-verified production adopting organizations.' :
            cutoff === latest ? 'Size is the indexed source-quote ReleaseUnit count.' :
                'Size is a lower bound from dated edges visible in the selected scope and confirmed adoption evidence.';
        summary.textContent = `${drawn.length} of ${catalogNodes.length} mapped concepts · ${drawnEdges.length} of ${visibleEdges.length} links · through ${cutoff}. ${sizeof}`;
        const H = 502, W = 718, x = val => 20 + val * (W - 40), y = val => 20 + val * (H - 40);
        const svg = svgEl('svg', {viewBox:`0 0 ${W} ${H}`, width:'100%', class:'p4-star-map',
            role:'group','aria-label':`Concept landscape through ${cutoff}`});
        Object.entries(DOMAINS).forEach(([key,[label,ink]], index) => {
            const gx = index % 2 * W/2, gy = Math.floor(index / 2) * H/2;
            svg.append(svgEl('rect', {x:gx, y:gy, width:W/2,height:H/2,fill:`var(${ink})`,opacity:'.055',
                stroke:'var(--border-hairline)'}));
            svg.append(svgEl('rect', {x:gx+.5,y:gy+.5,width:W/2-1,height:H/2-1,fill:'none',
                stroke:'var(--border-hairline)'}));
            svg.append(svgEl('text', {x:gx+14,y:gy+22,fill:`var(${ink})`,'font-size':14,
                'font-family':'var(--font-mono)'}, label));
            svg.setAttribute(`data-domain-${key}`, label);
        });
        for (const edge of drawnEdges) {
            const first = nodes.get(edge.source), second = nodes.get(edge.target);
            const between = first.primary_domain !== second.primary_domain;
            const coord = {x1:x(first.x),y1:y(first.y),x2:x(second.x),y2:y(second.y)};
            const group = svgEl('g', {'data-selection':edge.edge_id, class:'p4-star-edge'});
            group.append(svgEl('line', {...coord, stroke:'var(--ink-primary)', 'stroke-width':11, 'stroke-opacity':0}));
            const stroke = cross.checked && between ? 'var(--accent-terracotta)' : 'var(--accent-steel)';
            group.append(svgEl('line', {...coord, stroke, 'stroke-width':cross.checked && between ? 2 : 1.2,
                opacity:cross.checked ? between ? '.9' : '.18' : '.44', 'pointer-events':'none'}));
            const label = `${name(edge.source)} to ${name(edge.target)} · ${edge.scope} link`;
            group.append(svgEl('title', {}, label));
            svg.append(focusableMark(group, label, mark => pickEdge(edge, mark)));
        }
        const maxSize = Math.max(0,...drawn.map(row => Math.abs(row[metric.value])));
        const chartLabels = svgEl('g', {'aria-hidden':'true','pointer-events':'none'});
        const occupied = [[0,0,150,26],[W/2,0,155,26],[0,H/2,178,26],[W/2,H/2,160,26]];
        const collide = ([x1,y1,w1,h1], [x2,y2,w2,h2]) => x1 < x2+w2 && x2 < x1+w1 && y1 < y2+h2 && y2 < y1+h1;
        for (const row of drawn) {
            const node = row.node;
            const cx=x(node.x),cy=y(node.y),id=node.concept_id;
            const value = row[metric.value];
            const r = 4.7 + (maxSize > 0 ? 7.7 * Math.sqrt(Math.abs(value) / maxSize) : 0);
            const group = svgEl('g', {'data-selection':id, class:'p4-star-node'});
            group.append(svgEl('circle', {cx,cy,r:Math.max(13,r+4),fill:'transparent'}));
            group.append(svgEl('circle', {cx,cy,r, fill:`var(${DOMAINS[node.primary_domain]?.[1] || '--accent-cobalt'})`,
                stroke:'var(--bg-page)','stroke-width':1.6,'stroke-dasharray':value < 0 ? '3 2' : 'none'}));
            const valueLabel = metric.value === 'growth' ? value.toFixed(2) : String(value);
            group.append(svgEl('title', {}, `${name(id)} · ${valueLabel}`));
            svg.append(focusableMark(group, `${name(id)} · ${valueLabel}`, mark => pickNode(id, mark)));
            if (chartLabels.childElementCount < 16) {
                const title = name(id);
                const width = title.length * 6.4;
                const starBoxes = drawn.filter(item => item !== row)
                    .map(item => [x(item.node.x)-13, y(item.node.y)-13, 26, 26]);
                for (const [px,py] of [[cx+r+5,cy-7], [cx-r-5-width,cy-7], [cx-width/2,cy-r-17],[cx-width/2,cy+r+5]]) {
                    const box = [px,py,width,13];
                    if (px < 5 || px+width > W-5 || py < 6 || py+13 > H-6 ||
                        [...occupied, ...starBoxes].some(other => collide(box,other))) continue;
                    occupied.push(box);
                    chartLabels.append(svgEl('text',{x:px,y:py+10,fill:'var(--ink-primary)','font-size':11,
                        style:'paint-order:stroke;stroke:var(--bg-page);stroke-width:3px;stroke-linejoin:round'},title));
                    break;
                }
            }
        }
        svg.append(chartLabels);
        primary.replaceChildren(svg);
        if (!drawn.length) primary.append(newNode('p', 'No mapped concepts for these filters and dates.', 'muted'));
        const other = needle ? [...dictionary.values()].filter(concept =>
            exposes(concept) && !nodes.has(concept.concept_id)).slice(0, 24) : [];
        const links = newNode('div', undefined, 'p4-controls');
        for (const {node} of drawn) links.append(button(name(node.concept_id), e => pickNode(node.concept_id, e.currentTarget)));
        for (const concept of other) links.append(button(`${concept.canonical_name} · vocabulary only`,
            e => pickNode(concept.concept_id, e.currentTarget)));
        if (!links.childElementCount) links.append(newNode('p', 'No concepts to show.', 'muted'));
        list.replaceChildren(newNode('summary', 'Browse concepts as text (keyboard and touch)'), links);
        if (needle) list.open = true;
        rerenderPanel();
        primary.querySelectorAll('[data-selection]').forEach(el => {
            const pressed = el.dataset.selection === selection?.id;
            el.setAttribute('aria-pressed', String(pressed));
            el.classList.toggle('p4-selected', pressed);
        });
    }
    for (const element of [query, domain, type, metric, scope, slider, cross]) element.addEventListener('input', render);
    render();
}

const LANES = ['Method proposed', 'Flagship adoption', 'Inference / training framework support', 'Ablation / independent evaluation'];
const monthIndex = value => {
    const [year, month] = value.split('-').map(Number);
    return year * 12 + month - 1;
};
function evolutionPlate(grouped) {
    const svg = svgEl('svg', {viewBox:'0 0 740 245',width:'100%',class:'p4-evolution-plate',
        role:'group','aria-label':'Evolution timeline with shared calendar scale'});
    const points = grouped.flat().filter(({edge}) => /^\d{4}-\d{2}$/.test(edge.month || ''));
    const distinct = unique(points.map(({edge}) => edge.month)).sort();
    if (!distinct.length) return null;
    const a = monthIndex(distinct[0]), b = monthIndex(distinct.at(-1));
    const pointX = month => b === a ? 475 : 256 + (monthIndex(month) - a)/(b-a)*451;
    const y = i => 60 + 49*i;
    const ticks = [];
    for (const month of distinct) {
        const x = pointX(month);
        if (ticks.length && x - pointX(ticks.at(-1)) < 80) {
            if (month === distinct.at(-1) && ticks.length > 1) ticks[ticks.length - 1] = month;
            continue;
        }
        ticks.push(month);
    }
    for (const month of ticks) {
        const x = pointX(month);
        svg.append(svgEl('line',{x1:x,x2:x,y1:31,y2:219,stroke:'var(--border-hairline)'}),
            svgEl('text',{x,y:22,'text-anchor':'middle','font-family':'var(--font-mono)','font-size':12,fill:'var(--ink-muted)'},month));
    }
    const labels = ['Method proposed','Flagship adoption','Framework support','Ablation / evaluation'];
    grouped.forEach((events, index) => {
        const cy = y(index);
        svg.append(svgEl('text',{x:15,y:cy+4,'font-size':14,fill:'var(--ink-primary)'},labels[index]),
            svgEl('line',{x1:230,x2:724,y1:cy,y2:cy,stroke:'var(--border-hairline)'}));
        const perMonth = new Map();
        for (const event of events.filter(({edge}) => /^\d{4}-\d{2}$/.test(edge.month || ''))) {
            if (!perMonth.has(event.edge.month)) perMonth.set(event.edge.month, []);
            perMonth.get(event.edge.month).push(event);
        }
        for (const [month, pointsInMonth] of perMonth) {
            const cx = pointX(month);
            const mark = svgEl('g');
            const proxy = pointsInMonth.some(({edge}) => edge.date_proxy);
            const label = `${labels[index]} · ${month} · ${pointsInMonth.length} event(s)${proxy ? ' · includes release proxies' : ''}`;
            mark.append(svgEl('circle',{cx,cy,r:14,fill:'transparent'}),
                svgEl('circle',{cx,cy,r:7,fill:proxy ? 'var(--bg-page)' : 'var(--accent-cobalt)',
                    stroke:'var(--accent-cobalt)','stroke-width':2}),
                svgEl('title',{},label));
            if (pointsInMonth.length > 1) mark.append(svgEl('text',{x:cx,y:cy+23,'text-anchor':'middle',
                'font-family':'var(--font-mono)','font-size':12,fill:'var(--ink-muted)'},String(pointsInMonth.length)));
            svg.append(focusableMark(mark, label, () => {
                for (const {detail} of pointsInMonth) detail.open = true;
                pointsInMonth[0].detail.querySelector('summary')?.focus();
            }));
        }
    });
    return svg;
}

export function evolution(root, data) {
    const {dictionary, nodes, facts, units, documents, evidence, name} = getState(data);
    const catalog = dictionary.size ? [...dictionary.values()] : [...nodes.values()];
    catalog.sort((a,b) => a.canonical_name.localeCompare(b.canonical_name));
    const search = newNode('input'); search.type = 'search'; search.placeholder = 'Try MoE, sparse attention, GRPO';
    const picker = select([]);
    const toolbar = newNode('div', undefined, 'p4-controls');
    toolbar.append(labeled('Filter by name or alias', search), labeled('Core technology', picker));
    const plate = newNode('div', undefined, 'p4-chart');
    const ribbon = newNode('div', undefined, 'p4-lanes');
    const summary = newNode('p', '', 'muted'); summary.setAttribute('aria-live', 'polite');
    const transfer = newNode('div');
    const initial = facts.find(edge => edge.relation === 'adopts' && dictionary.has(edge.concept_id))?.concept_id ||
        catalog[0]?.concept_id;
    root.append(newNode('p', 'Follow cited events within this evidence snapshot. An empty lane means no verified event for this concept; it is not a claim that the event never happened.', 'muted'),
        toolbar, summary, transfer, plate, ribbon);
    function render() {
        ribbon.replaceChildren();
        const id = picker.value;
        transfer.replaceChildren();
        crossingTrajectory(transfer, data.signals?.trajectories, id);
        const grouped = LANES.map(() => []), lanePoints = LANES.map(() => []);
        if (id) for (const edge of facts) {
            if (![edge.concept_id, edge.target, edge.source].includes(id)) continue;
            // Addresses/mentions establish a problem relation, not a first proposal.
            // Generic benchmark scores are not independent evaluations of a specific mechanism.
            let lane = -1;
            if (edge.relation === 'adopts' && edge.flagship) lane = 1;
            else if (edge.relation === 'implements') lane = 2;
            else if (edge.relation === 'rejects_in_ablation' ||
                     (edge.relation === 'evaluated_on' && edge.concept_id === id &&
                      (edge.evidence_ids || []).some(ref => evidence.get(ref)?.source_type === 'independent_eval'))) lane = 3;
            if (lane >= 0) grouped[lane].push(edge);
        }
        summary.textContent = id ?
            `${name(id)} · ${grouped.flat().length} dated or undated source-backed events. Catalog release months are proxies, not dates of first use.` :
            'No taxonomy concept matches the search.';
        grouped.forEach((edges, index) => {
            const lane = elGroup(LANES[index]);
            edges.sort((a,b) => (a.month || '9999').localeCompare(b.month || '9999') || a.edge_id.localeCompare(b.edge_id));
            for (const edge of edges) {
                const unit = units.get(edge.release_unit_id);
                const source = index === 2 ? edge.source_label || edge.source : unit?.name || edge.release_unit_id;
                const attribute = edge.observed_usage_stage ? ` · ${edge.observed_usage_stage}` : '';
                const time = edge.month ? `${edge.month}${edge.date_proxy ? ' (release proxy)' : ''}` : 'Date not disclosed';
                const title = `${time} · ${source}${edge.org ? ` · ${edge.org}` : ''}${attribute}`;
                const disclosure = newNode('details', undefined, 'p4-lane-event');
                disclosure.append(newNode('summary', title));
                if (edge.relation === 'adopts' && !edge.release_scoped) {
                    disclosure.append(newNode('p', 'Variant-scoped; not confirmed for all variants in this release.', 'muted'));
                }
                if (edge.relation === 'rejects_in_ablation') disclosure.append(newNode('p', 'Rejected in ablation.', 'muted'));
                if (edge.relation === 'evaluated_on') disclosure.append(newNode('p', 'Independent evaluation.', 'muted'));
                quotes(disclosure, edge.evidence_ids, evidence, documents);
                lane.append(disclosure);
                lanePoints[index].push({edge, detail:disclosure});
            }
            if (!edges.length) lane.append(newNode('p', index === 0 ?
                'Not Disclosed in this snapshot. Adoption or citation does not establish a first proposal.' :
                NO_EVIDENCE, 'muted'));
            ribbon.append(lane);
        });
        const timeline = evolutionPlate(lanePoints);
        plate.replaceChildren(...(timeline ? [timeline, newNode('small', 'Hollow markers include catalog release proxies; dated events only.')] : []));
    }
    function options(selected) {
        const needle = search.value.trim().toLocaleLowerCase();
        const concepts = catalog.filter(c => !needle || [c.canonical_name, ...(c.aliases || []), c.concept_id]
            .join(' ').toLocaleLowerCase().includes(needle));
        const next = select(concepts.map(c => [c.concept_id,c.canonical_name]));
        picker.replaceChildren(...next.children);
        picker.disabled = !concepts.length;
        if (concepts.some(c => c.concept_id === selected)) picker.value = selected;
        render();
    }
    picker.addEventListener('change', render);
    search.addEventListener('input', () => options(picker.value));
    options(initial);
}
