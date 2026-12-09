/* Phase 6. This plate displays observations and ranking, never inferred readiness. */
const targets = {
    lab_to_flagship: 'Lab → Flagship',
    lab_to_infra: 'Lab → Infra',
};
const lanes = {
    academic: 'Academic papers',
    early_echo: 'Core citation or ablation',
    flagship: 'Flagship adoption',
    infra: 'Framework support',
};
const SVG = 'http://www.w3.org/2000/svg';
const monthPattern = /^\d{4}-(0[1-9]|1[0-2])$/;
const datePattern = /^\d{4}-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01]))?$/;
const word = (s, fallback = '') => typeof s === 'string' && s.trim() ? s : fallback;
const el = (tag, value, cls) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    if (cls) node.className = cls;
    return node;
};
const mark = (tag, attrs, value) => {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (value !== undefined) node.textContent = value;
    return node;
};
function sourceLink(url, label) {
    try {
        const u = new URL(url);
        if (u.protocol === 'https:' && !u.username && !u.password) {
            const a = el('a', label);
            a.href = u.href;
            a.rel = 'noreferrer noopener';
            return a;
        }
    } catch { /* Invalid provenance URL remains visible as plain text. */ }
    return el('span', label);
}
async function optional(name) {
    try {
        const r = await fetch(new URL('./signals/' + name + '.json', import.meta.url),
            {cache: 'no-cache', credentials: 'same-origin'});
        if (!r.ok) return null;
        const data = await r.json();
        return data?.schema_version === 1 ? data : null;
    } catch { return null; }
}
let cached;
export function crossingData() {
    return cached ??= Promise.all([optional('crossing_watchlist'), optional('concept_trajectories')])
        .then(([watchlist, trajectories]) => ({watchlist, trajectories}));
}
function rowsFor(data, target) {
    const rows = data?.target_rows?.[target] ?? data?.targets?.[target] ?? data?.watchlists?.[target];
    return Array.isArray(rows) ? rows : Array.isArray(rows?.candidates) ? rows.candidates : Array.isArray(rows?.rows) ? rows.rows : [];
}
function displayDriver(driver) {
    if (typeof driver === 'string') return driver;
    const c = typeof driver?.contribution === 'number' && Number.isFinite(driver.contribution)
        ? driver.contribution : 0;
    const direction = driver?.direction === 'positive' || c > 0 ? '↑ '
        : driver?.direction === 'negative' || c < 0 ? '↓ ' : '';
    const v = driver?.value;
    const value = typeof v === 'number' && Number.isFinite(v)
        ? ` · ${new Intl.NumberFormat('en', {maximumFractionDigits: 3}).format(v)}`
        : typeof v === 'string' ? ` · ${v}` : '';
    return direction + word(driver?.label, word(driver?.feature, 'Recorded driver')) + value;
}
export function crossingWatchlist(root, {watchlist}, taxonomy = []) {
    const box = el('section', undefined, 'atlas-section p6-watch');
    box.append(el('h2', 'Crossing Watchlist'),
        el('p', 'Early signals to investigate, not confirmed adoption or predicted probabilities.', 'atlas-note'));
    if (!watchlist) {
        box.append(el('p', 'No versioned signal snapshot is available.', 'atlas-note'));
        root.append(box);
        return;
    }
    const label = word(watchlist.as_of, 'Not disclosed');
    box.append(el('p', `Signal snapshot · ${label} UTC`, 'atlas-kicker'));
    if (typeof watchlist.source_scope === 'string' && watchlist.source_scope.trim()) {
        box.append(el('p', watchlist.source_scope, 'atlas-note'));
    }
    const controls = el('div', undefined, 'atlas-controls');
    controls.setAttribute('role', 'group');
    controls.setAttribute('aria-label', 'Crossing target');
    const result = el('div', undefined, 'p6-results');
    const message = el('p', undefined, 'atlas-note');
    message.setAttribute('role', 'status');
    const buttons = new Map();
    const durations = [6, 12].filter(n => watchlist.horizons?.[n]?.targets);
    let period = durations[0] ?? watchlist.horizon_months;
    let selected = 'lab_to_flagship';
    const names = new Map(taxonomy.map(row => [row.concept_id, row.canonical_name]));
    function render(target) {
        selected = target;
        for (const [k, b] of buttons) b.setAttribute('aria-pressed', String(target === k));
        const sheet = watchlist.horizons?.[period] ?? watchlist;
        const rows = rowsFor(sheet, target).filter(r => r?.concept_id).slice(0, 10);
        result.replaceChildren();
        message.textContent = rows.length
            ? `${rows.length} ranked ${rows.length === 1 ? 'signal' : 'signals'} · ${targets[target]}`
            : `No eligible signals for ${targets[target]} in this snapshot. Unobserved is not a negative result.`;
        if (!rows.length) return;
        const list = el('ol', undefined, 'p6-ranking');
        rows.forEach((row, i) => {
            const item = el('li', undefined, 'p6-candidate');
            const heading = el('h3', word(row.canonical_name, word(row.label, names.get(row.concept_id) ?? row.concept_id)));
            const band = word(row.rank_band, word(row.level, word(row.tier, word(row.rank_tier, 'Watch'))));
            const rank = Number.isInteger(row.rank) && row.rank > 0 ? row.rank : i + 1;
            const windowMonths = row.horizon_months ?? sheet.horizon_months ?? period;
            const horizon = [6, 12].includes(windowMonths) ? ` · ${windowMonths} months` : '';
            const key = row.current_stage ?? row.stage;
            const stage = lanes[key] ?? word(key, 'Stage not established').replaceAll('_', ' ');
            const momentum = typeof row.momentum_score === 'number' && Number.isFinite(row.momentum_score)
                ? ` · Momentum ${new Intl.NumberFormat('en', {maximumFractionDigits: 2}).format(row.momentum_score)}` : '';
            item.append(el('p', `Rank ${rank} · ${band}${horizon}${momentum}`, 'atlas-kicker'), heading,
                el('p', stage, 'atlas-note'));
            const drivers = Array.isArray(row.drivers) ? row.drivers.slice(0, 3) : [];
            const sources = row.representative_papers ?? row.papers;
            const papers = Array.isArray(sources) ? sources.filter(p => p && typeof p === 'object').slice(0, 3) : [];
            if (drivers.length) {
                const list = el('ul');
                for (const driver of drivers) list.append(el('li', displayDriver(driver)));
                item.append(list);
            }
            if (papers.length) {
                const reveal = el('details');
                reveal.append(el('summary', 'Representative papers'));
                const list = el('ul');
                for (const paper of papers) {
                    const li = el('li');
                    li.append(sourceLink(paper.url ?? paper.arxiv_url, word(paper.title, 'Source paper')));
                    const d = word(paper.published_v1_date, word(paper.published_date));
                    if (d) li.append(document.createTextNode(` · ${d}`));
                    list.append(li);
                }
                reveal.append(list);
                item.append(reveal);
            }
            list.append(item);
        });
        result.append(list);
    }
    for (const [target, label] of Object.entries(targets)) {
        const b = el('button', label);
        b.type = 'button';
        b.addEventListener('click', () => render(target));
        buttons.set(target, b);
        controls.append(b);
    }
    if (durations.length > 1) {
        const label = el('label', 'Horizon');
        const picker = el('select');
        for (const n of durations) {
            const option = el('option', `${n} months`); option.value = n; picker.append(option);
        }
        picker.addEventListener('change', () => { period = Number(picker.value); render(selected); });
        label.append(picker);
        controls.append(label);
    }
    box.append(controls, message, result);
    root.append(box);
    render('lab_to_flagship');
}
function monthIndex(s) { const [y, m] = s.split('-').map(Number); return y * 12 + m - 1; }
function pointsOf(concept) {
    const out = new Map();
    for (const r of Array.isArray(concept?.months) ? concept.months : []) {
        if (monthPattern.test(r?.month) && Number.isSafeInteger(r.paper_count_m) && r.paper_count_m >= 0) {
            out.set(r.month, {month: r.month, count: r.paper_count_m});
        }
    }
    return [...out.values()].sort((a, b) => a.month.localeCompare(b.month)).slice(-120);
}
function eventsOf(concept) {
    return (Array.isArray(concept?.events) ? concept.events : [])
        .filter(r => r && Object.hasOwn(lanes, r.stage) && datePattern.test(r.date))
        .sort((a, b) => a.date.localeCompare(b.date));
}
function timeline(points, events) {
    const months = [...points.map(p => p.month), ...events.map(e => e.date.slice(0, 7))].sort();
    const start = monthIndex(months[0]), last = monthIndex(months.at(-1));
    const duration = Math.max(1, last - start);
    const max = Math.max(1, ...points.map(p => p.count));
    const x = m => 147 + (monthIndex(m) - start) * 600 / duration;
    const y = n => 96 - n * 58 / max;
    const svg = mark('svg', {viewBox:'0 0 768 226', class:'p6-trajectory-plot', role:'img',
        'aria-label':'Observed monthly paper counts and three source-backed transfer stages. Details follow.'});
    const rows = [['Academic papers', 96], ['Core echo', 131], ['Flagship', 166], ['Framework', 201]];
    for (const [label, cy] of rows) {
        svg.append(mark('text',{x:5,y:cy,class:'p6-trajectory-axis'},label),
            mark('line',{x1:147,y1:cy,x2:747,y2:cy,class:'p6-trajectory-rule'}));
    }
    svg.append(mark('text',{x:147,y:219,class:'p6-trajectory-axis'},months[0]));
    if (months[0] !== months.at(-1)) {
        svg.append(mark('text',{x:747,y:219,'text-anchor':'end',class:'p6-trajectory-axis'},months.at(-1)));
    }
    if (points.length) {
        svg.append(mark('text',{x:142,y:38,'text-anchor':'end',class:'p6-trajectory-axis'},max));
        const path = points.map((p, i) => {
            const continuous = i > 0 && monthIndex(p.month) - monthIndex(points[i - 1].month) === 1;
            return (continuous ? 'L' : 'M') + x(p.month) + ' ' + y(p.count);
        }).join(' ');
        svg.append(mark('path',{d:path,class:'p6-trajectory-line'}));
        for (const p of points) {
            const dot = mark('circle',{cx:x(p.month),cy:y(p.count),r:2.5,class:'p6-trajectory-dot'});
            dot.append(mark('title',{},`${p.month} · ${p.count} papers`)); svg.append(dot);
        }
    }
    const cy = {academic:96,early_echo:131,flagship:166,infra:201};
    for (const event of events) {
        const dot = mark('circle',{cx:x(event.date.slice(0,7)),cy:cy[event.stage],r:4,class:'p6-trajectory-event'});
        dot.append(mark('title',{},`${event.date} · ${lanes[event.stage]} · ${word(event.label)}`));
        svg.append(dot);
    }
    return svg;
}
export function crossingTrajectory(root, trajectories, conceptId, {allowLatest=true} = {}) {
    if (!trajectories || !conceptId || !Object.hasOwn(trajectories.concepts ?? {}, conceptId)) return;
    const concept = trajectories.concepts[conceptId];
    const section = el('section', undefined, 'p6-trajectory');
    section.append(el('h3', 'Crossing trajectory'));
    if (!allowLatest) {
        section.append(el('p', 'The signal snapshot is not shown at a historical landscape cutoff.', 'atlas-note'));
        root.append(section);
        return;
    }
    const points = pointsOf(concept), events = eventsOf(concept);
    if (!points.length && !events.length) {
        section.append(el('p', 'No eligible signal observations in this snapshot.', 'atlas-note'));
    } else {
        section.append(el('p', `Signal snapshot · ${word(trajectories.as_of, 'not disclosed')} UTC. Gaps are unobserved; lines do not imply causation.`, 'atlas-note'),
            timeline(points, events));
        const evidence = el('ol', undefined, 'p6-milestones');
        for (const [stage, label] of Object.entries(lanes)) {
            const row = el('li');
            row.append(el('strong', label));
            const use = events.filter(e => e.stage === stage);
            if (stage === 'academic' && points.length) row.append(el('p', `${points.length} observed monthly values.`));
            if (!use.length && !(stage === 'academic' && points.length)) row.append(el('p', 'Not observed in this snapshot.'));
            for (const event of use.slice(0, 10)) {
                const note = el('p');
                note.append(document.createTextNode(`${event.date} · `),
                    sourceLink(event.source_url ?? event.url, word(event.label, 'Recorded observation')));
                if (Array.isArray(event.evidence_ids) && event.evidence_ids.length) {
                    note.append(el('small', ` · Evidence: ${event.evidence_ids.join(', ')}`));
                }
                row.append(note);
            }
            if (use.length > 10) row.append(el('p', `Showing 10 of ${use.length} recorded events.`, 'atlas-note'));
            evidence.append(row);
        }
        section.append(evidence);
        if (points.length) {
            const detail = el('details');
            detail.append(el('summary', 'Read monthly counts'));
            const table = el('table');
            table.append(el('caption', 'Observed monthly academic paper counts'));
            const thead = el('thead'), header = el('tr');
            for (const name of ['Month', 'Papers']) {
                const th = el('th', name);
                th.scope = 'col'; header.append(th);
            }
            thead.append(header); table.append(thead);
            const body = el('tbody');
            for (const p of points) {
                const tr = el('tr');
                tr.append(el('td', p.month), el('td', p.count));
                body.append(tr);
            }
            table.append(body); detail.append(table); section.append(detail);
        }
    }
    root.append(section);
}
