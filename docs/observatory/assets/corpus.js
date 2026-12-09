/* The structured Source Corpus uses the same evidence snapshot as the other views. */
(() => {
  'use strict';
  const root = document.getElementById('v22-corpus');
  if (!root) return;
  function element(tag, text, attrs={}) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key,value);
    return el;
  }
  function sourceLink(url, label) {
    try {
      const src = new URL(url);
      if (src.protocol === 'https:' && !src.username && !src.password) return element('a',label,{href:src.href});
    } catch { /* Invalid or missing source is visible, never linked. */ }
    return element('span','No linked source');
  }
  const tiers = {
    tier_1_full_report:'Tier 1 · Technical report',
    tier_2_system_card_or_blog:'Tier 2 · System card / technical page',
    tier_3_model_card:'Tier 3 · Model card',
    tier_4_stub_or_empty:'Tier 4 · Depth not verified',
  };
  function appendTo(map,key,value) {
    if (!map.has(key)) map.set(key,[]);
    map.get(key).push(value);
  }
  function render(bundle) {
    const variants = new Map(), quotes = new Map();
    for (const row of bundle.variants) appendTo(variants,row.document_id,row);
    for (const quote of bundle.evidence) {
      if (quote.verified_in_source === true && quote.verbatim_quote?.trim()) appendTo(quotes,quote.doc_id,quote);
    }
    const docs = bundle.documents.map(doc => {
      const members = variants.get(doc.doc_id) || [];
      return {...doc, members, quotes: quotes.get(doc.doc_id) || [],
        title: members.map(row=>row.name).slice(0,3).join(' · ') || doc.source_document_id || doc.doc_id,
        date: members.map(row=>row.released_on).filter(Boolean).sort().at(-1) || ''};
    }).sort((a,b)=>b.date.localeCompare(a.date) || a.title.localeCompare(b.title));
    const stats = element('p',
      `Snapshot ${bundle.metadata.as_of} · N = ${docs.length} normalized documents · ${docs.filter(d=>d.url).length} linked · ${docs.filter(d=>d.quotes.length).length} with verified quotes · ${docs.filter(d=>!d.url).length} unlinked. Catalog dates are release proxies, not observation dates.`,
      {class:'v22-corpus-meta'});
    const form = element('div',undefined,{class:'v22-corpus-controls'});
    const query = element('input',undefined,{type:'search',placeholder:'Model, publisher or document','aria-label':'Search source corpus'});
    const filter = element('select',undefined,{'aria-label':'Disclosure tier'});
    filter.append(element('option','All disclosure tiers',{value:''}));
    for (const [id, text] of Object.entries(tiers)) filter.append(element('option',text,{value:id}));
    const verified = element('input',undefined,{type:'checkbox'});
    const label = element('label'); label.append(verified,' With verified quotes only');
    form.append(query,filter,label);
    const summary = element('p',undefined,{role:'status',class:'v22-corpus-meta'});
    const list = element('ul',undefined,{class:'v22-corpus-list'});
    const pagination = element('div',undefined,{class:'v22-corpus-controls'});
    const prev = element('button','Previous',{type:'button'}), next = element('button','Next',{type:'button'});
    pagination.append(prev,next);
    root.replaceChildren(stats,form,summary,list,pagination);
    const pageSize=20;
    let page=0;
    function update() {
      const needle=query.value.trim().toLocaleLowerCase();
      const rows=docs.filter(doc=> (!filter.value || doc.disclosure_tier===filter.value) &&
        (!verified.checked || doc.quotes.length) &&
        (!needle || [doc.title,doc.url,...doc.members.flatMap(row=>[row.name,row.publisher])]
          .filter(Boolean).join(' ').toLocaleLowerCase().includes(needle)));
      page=Math.max(0,Math.min(page,Math.ceil(rows.length/pageSize)-1));
      list.replaceChildren();
      for (const doc of rows.slice(page*pageSize,(page+1)*pageSize)) {
        const row=element('li'), details=element('details'), label=element('summary',doc.title);
        const info=element('p',`${tiers[doc.disclosure_tier] || 'Tier unknown'} · ${doc.date || 'Catalog date unknown'} · ${doc.quotes.length} verified quotes`,
          {class:'v22-corpus-meta'});
        details.append(label,info,sourceLink(doc.url,'Publisher document'));
        if (doc.members.length>1) details.append(element('p',doc.members.map(member=>member.name).join(' · ')));
        if (!doc.quotes.length) details.append(element('p','No verified extract in this snapshot. This does not imply non-adoption.'));
        for (const quote of doc.quotes) {
          const card=element('blockquote',quote.verbatim_quote,{class:'v22-corpus-quote'});
          const section=Array.isArray(quote.section_path)?quote.section_path.join(' / '):quote.section_path;
          const locator=typeof quote.page_or_anchor==='number'?`p. ${quote.page_or_anchor}`:quote.page_or_anchor;
          const cite=element('p',[section,locator,quote.human_reviewed?'Human reviewed':'Source matched'].filter(Boolean).join(' · '),
            {class:'v22-corpus-meta'});
          cite.append(' · ',sourceLink(quote.source_url,'Check the source'));
          card.append(cite); details.append(card);
        }
        row.append(details); list.append(row);
      }
      const from=rows.length?page*pageSize+1:0;
      summary.textContent=`${from}–${Math.min(rows.length,(page+1)*pageSize)} of ${rows.length} matching documents`;
      prev.disabled=page===0; next.disabled=(page+1)*pageSize>=rows.length;
    }
    for (const node of [query,filter,verified]) node.addEventListener('input',()=>{page=0;update();});
    prev.addEventListener('click',()=>{page--;update();});
    next.addEventListener('click',()=>{page++;update();});
    update();
  }
  fetch('atlas/data.json').then(response=>{
    if (!response.ok) throw new Error('Unavailable verified snapshot');
    return response.json();
  }).then(render).catch(()=>{
    root.replaceChildren(element('p','The Source Corpus snapshot is unavailable. The historical reading collection is still accessible below.',{role:'status'}));
  });
})();
