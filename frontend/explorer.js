'use strict';
/* Stitch-derived supplementary views. All values/counts come from SQL APIs. */
const explorerState = {values: null, ready: null, selection: {}, label: '', page: 0,
  result: null, libraryRequest: 0, insightsRequest: 0, hypotheses: null, selectedIds:new Set()};
const LIBRARY_FIELDS = {
  source: 'Source', rating: 'Rating', service_categories_contains: 'Service category',
  service_subcategories_contains: 'Service subcategory', research_tags_contains: 'Research theme',
  primary_barrier: 'Customer barrier', hypothesis: 'Hypothesis', evidence_relationship: 'Supporting / contradictory',
  classification_method: 'Classification method', classification_status: 'Classification status',
  human_reviewed: 'Human validation', requires_human_review: 'Requires human review', service_scope: 'Service scope',
};

function sourceControls() {
  const active=!!$('lib-evidence-frame')?.value;
  for(const key of Object.keys(LIBRARY_FIELDS)) if($(`lib-${key}`)){$(`lib-${key}`).disabled=active;$(`lib-${key}`).closest('label').hidden=active;}
  for(const id of ['library-search','library-from','library-to','library-sort','lib-relationship'])if($(id))$(id).disabled=active;
  $('library-search').closest('label').hidden=active;
  document.querySelector('.advanced-filters').hidden=active;
}

function selectControl(id, label, values, onChange) {
  const select = el('select', {attrs: {id, 'aria-label': label}});
  select.append(el('option', {text: 'All', attrs: {value: ''}}));
  for (const value of values || []) select.append(el('option', {
    text: label.includes('validation') || label === 'Requires human review' ? (value ? 'Yes' : 'No') : humanize(value), attrs: {value: String(value)},
  }));
  if (onChange) select.addEventListener('change', onChange);
  return el('label', {}, [document.createTextNode(label), select]);
}

async function ensureExplorer() {
  if (!explorerState.ready) explorerState.ready = api('/api/library/filters').then(values => {
    explorerState.values = values;
    const sourceFields=el('div',{attrs:{id:'supplement-source-fields'}});
    const frameControl=selectControl('lib-evidence-frame','Evidence frame',['customer_reviews',...values.evidence_frame],()=>{
      sourceFields.replaceChildren();
      const frame=$('lib-evidence-frame').value;
      for(const [key,options] of Object.entries(values.source_filters?.[frame] || {})) sourceFields.append(selectControl(`sup-${key}`,humanize(key),options.filter(v=>v!==null)));
      explorerState.page=0;explorerState.selection={};explorerState.selectedIds.clear();
      sourceControls();
      loadLibrary();
    });
    $('library-filters').append(frameControl,sourceFields);
    $('insights-filters').append(selectControl('ins-evidence-frame','Evidence frame',['overview','app_reviews','google_play','apple_app_store',...values.evidence_frame],()=>{
      const active=!!$('ins-evidence-frame').value;
      for(const id of ['ins-source','ins-rating','ins-service_categories_contains','compare-0','compare-1'])if($(id))$(id).disabled=active;
      configureInsightFilters();loadInsights();
    }));
    const primary=['source','service_categories_contains','rating','research_tags_contains'];
    for (const [key, label] of Object.entries(LIBRARY_FIELDS)) $(primary.includes(key) ? 'library-filters' : 'library-advanced').append(selectControl(`lib-${key}`, label, values[key]));
    $('library-advanced').append(selectControl('lib-relationship', 'Hypothesis relationship', values.hypothesis_relationship));
    for (const key of ['service_categories_contains', 'source', 'rating']) $('insights-filters').append(selectControl(`ins-${key}`, LIBRARY_FIELDS[key], values[key]));
    for (const [index, category] of ['beauty_grooming', 'cleaning'].entries()) {
      $('comparison-controls').append(selectControl(`compare-${index}`, `Category ${index + 1}`, values.service_categories_contains, loadInsights));
      $(`compare-${index}`).querySelector('option[value=""]').remove();
      $(`compare-${index}`).value = category;
    }
  }).catch(error => { explorerState.ready = null; throw error; });
  return explorerState.ready;
}

function fieldValue(key, raw) {
  const value = (explorerState.values[key] || []).find(v => String(v) === raw);
  return value === undefined ? raw : value;
}

async function openLibrary(selection, label) {
  showView('evidence');
  $('library-count').textContent = 'Loading evidence…';
  try {
    await ensureExplorer();
    explorerState.selection = structuredClone(selection || {});
    renderSourceNavigation('library-source-nav',selection?.evidence_frame || selection?.filters?.source || 'app_reviews');
    explorerState.selectedIds.clear();
    explorerState.label = label || '';
    $('lib-evidence-frame').value=selection?.evidence_frame || '';
    sourceControls();
    $('supplement-source-fields').replaceChildren();
    for(const [key,options] of Object.entries(explorerState.values.source_filters?.[selection?.evidence_frame] || {})) {
      $('supplement-source-fields').append(selectControl(`sup-${key}`,humanize(key),options.filter(v=>v!==null)));
      $(`sup-${key}`).value=selection?.filters?.[key] ?? '';
    }
    $('library-search').value = selection?.query || '';
    for (const key of Object.keys(LIBRARY_FIELDS)) $(`lib-${key}`).value = selection?.filters?.[key] ?? '';
    if (selection?.hypothesis_id) $('lib-hypothesis').value = selection.hypothesis_id;
    $('lib-relationship').value = selection?.relationship || '';
    document.querySelector('.advanced-filters').open=!!selection?.hypothesis_id || Object.keys(selection?.filters || {}).some(k=>!['source','rating','service_categories_contains','research_tags_contains'].includes(k));
    $('library-from').value = dateLabel(selection?.filters?.review_date_from).replace('—', '');
    $('library-to').value = dateLabel(selection?.filters?.review_date_to).replace('—', '');
    explorerState.page = 0;
    await loadLibrary();
  } catch (error) { $('library-count').textContent = error.message; }
}

function librarySelection() {
  const frame=$('lib-evidence-frame').value;
  if(frame){
    const selection={evidence_frame:frame,filters:{}};
    for(const [key,options] of Object.entries(explorerState.values.source_filters[frame] || {})){
      const raw=$(`sup-${key}`).value;
      if(raw!=='')selection.filters[key]=options.find(v=>String(v)===raw) ?? raw;
    }
    if(explorerState.selection.review_ids)selection.review_ids=explorerState.selection.review_ids;
    return selection;
  }
  const selection = {filters: {}, query: $('library-search').value.trim()};
  if ('review_ids' in explorerState.selection) selection.review_ids = explorerState.selection.review_ids;
  for (const key of Object.keys(LIBRARY_FIELDS)) {
    const raw = $(`lib-${key}`).value;
    if (raw !== '') selection.filters[key] = fieldValue(key, raw);
  }
  if ($('lib-relationship').value) {
    selection.hypothesis_id = selection.filters.hypothesis;
    delete selection.filters.hypothesis;
    delete selection.filters.evidence_relationship;
    selection.relationship = $('lib-relationship').value;
  }
  if ($('library-from').value) selection.filters.review_date_from = $('library-from').value;
  if ($('library-to').value) selection.filters.review_date_to = $('library-to').value;
  return selection;
}

async function loadLibrary() {
  const request = ++explorerState.libraryRequest;
  $('library-count').textContent = 'Searching…';
  $('library-ask').disabled = true;
  $('library-rows').textContent = '';
  $('library-rows').append(el('tr',{},[el('td',{attrs:{colspan:'5'}},[el('div',{class:'sk',style:'height:48px',attrs:{'aria-label':'Loading evidence'}})])]));
  $('library-pager').textContent = '';
  try {
    const result = await api('/api/library/search', {method: 'POST', body: {
      selection: librarySelection(), limit: 10, offset: explorerState.page * 10, sort: $('library-sort').value,
    }});
    if (request !== explorerState.libraryRequest) return;
    explorerState.result = result;
    $('library-rows').replaceChildren();
    const allowed=new Set(result.review_ids);
    explorerState.selectedIds=new Set([...explorerState.selectedIds].filter(id=>allowed.has(id)));
    $('library-count').textContent = `${int(result.count)} matching ${result.provenance ? result.provenance.frame+' source records · derived evidence only' : result.search_status==='privacy_limited'?'released statements':'review records'}`;
    const banner = $('library-scope');
    banner.textContent = '';
    banner.hidden = !('review_ids' in explorerState.selection) && !explorerState.label;
    if (!banner.hidden) banner.append(el('span', {text: explorerState.label || 'Exact selected review population'}),
      el('button', {class: 'btn-ghost', text: 'Search entire dataset', attrs: {type: 'button'}, on: {click: () => openLibrary({})}}));
    const active=$('library-active');active.replaceChildren();
    for(const [key,value]of Object.entries(librarySelection().filters || {}))active.append(el('span',{class:'tag active-filter',text:`${LIBRARY_FIELDS[key] || humanize(key)}: ${humanize(value)}`}));
    if(!$('lib-evidence-frame').value && $('library-search').value.trim())active.append(el('span',{class:'tag active-filter',text:`Search: ${$('library-search').value.trim()}`}));
    if(result.evidence_coverage){const c=result.evidence_coverage;active.append(el('span',{class:'muted',text:`${int(c.classified_reviews)} classified · ${int(c.released_public_statements)} released public statements · ${int(c.withheld_statements)} withheld. Text search covers released statements only.`}));}
    for (const record of result.records) {
      const tags = el('div', {class: 'tags'});
      for (const tag of record.research_tags.slice(0, 4)) tags.append(el('span', {class: 'tag', text: humanize(tag)}));
      const checkbox=el('input',{attrs:{type:'checkbox','aria-label':`Select review from ${sourceLabel(record.source)} on ${dateLabel(record.review_date)}`}});
      checkbox.checked=explorerState.selectedIds.has(record.review_id);
      checkbox.addEventListener('change',()=>{if(checkbox.checked)explorerState.selectedIds.add(record.review_id);else explorerState.selectedIds.delete(record.review_id);updateLibrarySelection();});
      const row = el('tr', {attrs: {'data-review-id': record.review_id}}, [
        el('td', {class:'selection-cell'}, [checkbox]),
        el('td', {}, [el('button',{class:'review-open',attrs:{type:'button','aria-label':'Inspect customer statement'},on:{click:()=>openRecord(record.review_id)}},[el('p', {class: 'review-preview', text: record.review_text.slice(0, 260) || (record.text_release_status ? 'Text withheld — unresolved privacy exception.' : 'Statement unavailable.')})])]),
        el('td', {}, [el('span', {text: sourceLabel(record.source)}), el('p', {class: 'muted', text: dateLabel(record.review_date)})]),
        el('td', {class:'rating',text: record.rating === null ? 'Unknown' : `${record.rating} / 5`}),
        el('td', {}, [el('p', {text: record.service_categories.map(humanize).join(', ')}), tags,
          el('p', {class: 'muted', text: `${humanize(record.classification_status)} · ${record.human_reviewed ? 'Human reviewed' : 'Not human validated'}`})]),
      ]);
      row.addEventListener('click',event=>{if(!event.target.closest('button,input'))openRecord(record.review_id);});
      $('library-rows').append(row);
    }
    if (!result.count) $('library-rows').append(el('tr', {}, [el('td', {text: result.search_status==='privacy_limited'?
      'No released public statements match this search. Withheld statements were not searched; this is not evidence that the topic is absent.' : 'No records match this selection. Clear or broaden filters.', attrs: {colspan: '5'}})]));
    const pager = $('library-pager');
    pager.append(el('button', {class: 'btn-ghost', text: 'Previous', disabled: explorerState.page === 0, attrs: {type: 'button'}, on: {click: () => { explorerState.page--; loadLibrary(); }}}),
      el('span', {text: `Page ${explorerState.page + 1} · ${int(result.count)} matching records`}),
      el('button', {class: 'btn-ghost', text: 'Next', disabled: !result.has_more, attrs: {type: 'button'}, on: {click: () => { explorerState.page++; loadLibrary(); }}}));
    updateLibrarySelection();
  } catch (error) { if (request === explorerState.libraryRequest) $('library-count').textContent = error.message; }
}

function updateLibrarySelection(){
  const n=explorerState.selectedIds.size;
  $('library-ask').disabled=!explorerState.result?.count;
  $('library-ask').textContent=n ? `Investigate ${int(n)} selected ${n===1?'review':'reviews'}` : 'Investigate matching evidence';
  for(const row of document.querySelectorAll('#library-rows tr[data-review-id]')){const selected=explorerState.selectedIds.has(row.dataset.reviewId);row.classList.toggle('is-selected',selected);row.querySelector('input').checked=selected;}
  const visible=explorerState.result?.records || [];
  $('library-select-page').checked=!!visible.length && visible.every(r=>explorerState.selectedIds.has(r.review_id));
  $('library-select-page').indeterminate=visible.some(r=>explorerState.selectedIds.has(r.review_id))&&!$('library-select-page').checked;
}

function inspectButton(selection, label, text) {
  return el('button', {class: 'btn-ghost', text: text || 'Inspect matching evidence', attrs: {type: 'button'}, on: {click: () => openLibrary(selection, label)}});
}
function metricCard(title, value, note, dark) {
  return el('article', {class: `card ${dark ? 'card-dark' : ''}`}, [el('div', {class: 'section-label', text: title}),
    el('div', {class: 'insight-metric', text: value}), el('p', {class: 'muted', text: note})]);
}
function sqlBars(group, onRow) {
  const wrap = el('div', {class: 'sql-bars'});
  for (const row of group.rows) {
    const label = row.value===null ? 'Unclassified / unavailable' : humanize(row.value);
    const line = analyticalRow(label,row,onRow ? ()=>onRow(row) : null);
    wrap.append(line);
  }
  return wrap;
}

async function openLegacyInsights() {
  showView('insights');
  try {
    await ensureExplorer();
    const [method, hypotheses] = await Promise.all([api('/api/insights/methodology'), api('/api/insights/hypotheses')]);
    explorerState.hypotheses = hypotheses;
    const summary = method.summary;
    $('insights-summary').textContent = '';
    $('insights-summary').append(metricCard('Review records', int(summary.total_reviews), 'Distinct exported records, not unique customers', true),
      metricCard('Human-validation coverage', `${int(summary.human_reviewed_reviews)} · ${pct(method.human_validation_percentage)}`, 'Existing classification labels remain provisional'),
       metricCard('Review dates', `${dateLabel(summary.review_date_range[0])} – ${dateLabel(summary.review_date_range[1])}`, 'Dates reflect the selected research snapshot'));
    $('insights-summary').lastElementChild.querySelector('.insight-metric').classList.add('date-metric');
    $('insights-coverage').replaceChildren();
    for (const [field, group] of Object.entries(method.distributions)) $('insights-coverage').append(el('article', {class: 'card'}, [el('h2', {text: humanize(field)}), sqlBars(group)]));
    const methodology = $('insights-methodology'); methodology.textContent = '';
    for (const text of [method.classification_methodology, method.deduplication, method.analysis, method.unavailable,
      `Collection timestamps: ${method.collection_period.join(' – ')}. Review dates and collection timestamps are different fields.`,
      `Dataset version: ${summary.dataset_version}.`, ...summary.limitations]) methodology.append(el('p', {text}));
    for (const row of method.classification_methods) methodology.append(el('p', {class: 'muted', text: `${humanize(row.method)}: ${int(row.count)} records`}));
    $('hypothesis-select').textContent = '';
    for (const h of hypotheses.hypotheses) $('hypothesis-select').append(el('option', {text: humanize(h.hypothesis_id), attrs: {value: h.hypothesis_id}}));
    renderHypothesis();
    await loadInsights();
  } catch (error) { $('insights-error').textContent = error.message; }
}

async function loadLegacyInsights() {
  const request = ++explorerState.insightsRequest;
  $('insights-error').textContent = 'Updating SQL summaries…';
  try {
    const filters = {};
    if($('ins-evidence-frame').value){
      const frame=$('ins-evidence-frame').value;
      const result=await api('/api/insights',{method:'POST',body:{filters:{evidence_frame:frame}}});
      if(request!==explorerState.insightsRequest)return;
      const fact=result.source_evidence;
      $('insights-problems').replaceChildren(metricCard(humanize(frame),`${int(fact.numerator)} / ${int(fact.denominator)}`,fact.limitations),inspectButton({evidence_frame:frame},'Separate source frame'));
      $('insights-comparison').replaceChildren();$('insights-repeat').replaceChildren();$('insights-error').textContent='Separate source denominator; not pooled with app reviews. No measured 90-day booking outcomes.';
      return;
    }
    for (const key of ['source', 'rating', 'service_categories_contains']) if ($(`ins-${key}`).value !== '') filters[key] = fieldValue(key, $(`ins-${key}`).value);
    const result = await api('/api/insights', {method: 'POST', body: {filters, categories: [$('compare-0').value, $('compare-1').value]}});
    if (request !== explorerState.insightsRequest) return;
    $('insights-problems').textContent = '';
    const known = {rows: result.barriers.rows.filter(r => !r.is_missing_classification)};
    const missing = {rows: result.barriers.rows.filter(r => r.is_missing_classification)};
    const drill = row => openLibrary({filters: {...filters, primary_barrier: row.value}}, row.is_missing_classification ? 'Missing barrier classifications' : humanize(row.value));
    $('insights-problems').append(el('article', {class: 'card problems-card'}, [el('h2', {text: 'Identified customer problems'}),
      el('p', {class: 'muted', text: `Denominator: ${int(result.barriers.denominator)} review records in the selected scope. Click a barrier to inspect its exact records.`}), sqlBars(known, drill)]),
      el('article', {class: 'card'}, [el('h2', {text: 'Unknown is not a customer problem'}), sqlBars(missing, drill), el('p', {text: result.limitation})]));
    $('insights-comparison').textContent = '';
    for (const category of result.comparisons) $('insights-comparison').append(el('article', {class: 'comparison-category'}, [
      el('h3', {text: humanize(category.category)}), el('p', {class: 'insight-metric', text: `${int(category.denominator)} records`}),
      sqlBars(category, row => openLibrary({filters: {...category.selection.filters, primary_barrier: row.value}}, 'Category / barrier population')),
      inspectButton(category.selection, 'Complete classified category population'),
    ]));
    $('insights-repeat').textContent = '';
    for (const signal of result.repeat_signals) $('insights-repeat').append(el('article', {class: 'signal-card'}, [
      el('span', {class: 'sub', text: signal.kind === 'intention' ? 'Explicitly reported intention' : 'Potential barrier to investigate'}),
      el('h3', {text: signal.label}), el('p', {class: 'insight-metric', text: int(signal.count)}), inspectButton(signal.selection, signal.label),
    ]));
    $('insights-error').textContent = '';
  } catch (error) { if (request === explorerState.insightsRequest) $('insights-error').textContent = error.message; }
}

function renderSourceNavigation(id,selected){
  const target=$(id),c=state.dataset?.research_catalog;if(!target||!c)return;
  target.replaceChildren();
  const options=id==='library-source-nav' ? [{id:'customer_reviews',display_name:'All customer reviews',record_count:c.customer_review_records,selection:{evidence_frame:'customer_reviews'}},...c.frames] : [{id:'overview',display_name:'All-source overview',record_count:null},...c.frames];
  for(const f of options){
    const button=el('button',{class:`source-tab${selected===f.id?' is-active':''}`,attrs:{type:'button','data-frame':f.id},on:{click:()=>{
      if(id==='library-source-nav')openLibrary(f.selection || {},f.display_name);
      else{$('ins-evidence-frame').value=f.id;configureInsightFilters();loadInsights();}
    }}},[document.createTextNode(f.display_name),...(f.record_count!==null?[el('span',{text:int(f.record_count)})]:[])]);
    target.append(button);
  }
}

function configureInsightFilters(){
  const frame=$('ins-evidence-frame').value || 'overview';
  const app=['app_reviews','google_play','apple_app_store'].includes(frame);
  for(const key of ['source','rating','service_categories_contains']){
    $(`ins-${key}`).closest('label').hidden=!app;
    $(`ins-${key}`).disabled=!app || (key==='source' && frame!=='app_reviews');
    $(`ins-${key}`).value='';
  }
  document.querySelectorAll('.source-filter-field').forEach(node=>node.remove());
  for(const [field,choices] of Object.entries(explorerState.values.source_filters[frame] || {})){
    const control=selectControl(`ins-sup-${field}`,humanize(field),choices.filter(x=>x!==null),loadInsights);control.classList.add('source-filter-field');$('insights-filters').append(control);
  }
}

async function openInsights(){
  showView('insights');
  try{
    await ensureExplorer();
    if(!$('ins-evidence-frame').value)$('ins-evidence-frame').value='overview';
    configureInsightFilters();
    const method=await api('/api/insights/methodology');
    const body=$('insights-methodology');body.replaceChildren();
    for(const text of [method.classification_methodology,`Independent human validation: ${int(method.summary.human_reviewed_reviews)} app-review records. This is distinct from assisted reference evaluation.`,method.unavailable,...method.summary.limitations])body.append(el('p',{text}));
    renderEvaluationFeature($('insights-evaluation'),state.dataset.research_catalog.classification_evaluation);
    await loadInsights();
  }catch(error){$('insights-error').textContent=error.message;}
}

async function loadInsights(){
  const request=++explorerState.insightsRequest;
  const frame=$('ins-evidence-frame').value || 'overview';
  renderSourceNavigation('insights-source-nav',frame);
  $('insights-error').textContent='Updating source-specific analysis…';
  for(const id of ['insights-summary','insights-problems','insights-comparison','insights-repeat'])$(id).replaceChildren();
  $('hypothesis-explorer').hidden=true;
  $('comparison-controls').closest('section').hidden=true;$('insights-repeat').closest('section').hidden=true;
  $('insights-problems').classList.add('corpus-groups');
  try{
    const filters={evidence_frame:frame};
    if(['app_reviews','google_play','apple_app_store'].includes(frame)){
      for(const field of ['source','rating','service_categories_contains'])if(!$(`ins-${field}`).disabled && $(`ins-${field}`).value!=='')filters[field]=fieldValue(field,$(`ins-${field}`).value);
    }else for(const [field,choices] of Object.entries(explorerState.values.source_filters[frame] || {})){
      const raw=$(`ins-sup-${field}`)?.value;if(raw)filters[field]=choices.find(x=>String(x)===raw) ?? raw;
    }
    const result=await api('/api/insights',{method:'POST',body:{filters}});
    if(request!==explorerState.insightsRequest)return;
    const c=state.dataset.research_catalog;
    if(frame==='overview'){
      $('insights-summary').append(metricCard('Customer review records',int(c.customer_review_records),c.review_total_definition),metricCard('App-store reviews',int(c.app_review_records),'Google Play and Apple; Trustpilot remains a separate frame'),metricCard('Classification Agreement',pct(c.classification_evaluation.overall_agreement.agreement*100),'Assisted reference comparison, not independent accuracy'));
      $('insights-problems').replaceChildren(...sourceTiles(c,f=>{$('ins-evidence-frame').value=f.id;configureInsightFilters();loadInsights();}));
      $('insights-error').textContent='Choose a source to explore its distributions. Source counts are not pooled into a review or retention rate.';
      return;
    }
    const meta=c.frames.find(f=>f.id===frame),n=result.population.numerator;
    $('insights-summary').append(metricCard(meta.display_name,int(n),'Records in the selected source/filter population'),metricCard('Classification coverage',meta.classification.classified===null?'Structured evidence':`${int(meta.classification.classified)} / ${int(meta.record_count)}`,meta.classification.method),metricCard('Source coverage',`${meta.date_coverage.from || 'Unknown'} – ${meta.date_coverage.to || 'Unknown'}`,`${int(meta.date_coverage.unknown)} records have unknown dates/periods`));
    for(const group of result.groups){
      const article=el('article',{class:'card'},[el('h2',{text:humanize(group.field)}),el('p',{class:'muted',text:`Denominator: ${int(group.numerator)} records in ${meta.display_name}. Click a value for exact evidence.`})]);
      const rows=group.rows.map(row=>({...row,value:row.value===null?'Unclassified / unavailable':row.value}));
      article.append(sqlBars({rows},row=>{
        const ids=group.rows.find(r=>(r.value===null?'Unclassified / unavailable':r.value)===row.value)?.evidence_ids;
        const selection={...group.selection,review_ids:ids || group.evidence_ids};
        if(!ids && group.group_by)selection.filters={...selection.filters,[group.group_by]:row.value};
        openLibrary(selection,`${meta.display_name} · ${humanize(row.value)}`);
      }));
      $('insights-problems').append(article);
    }
    if(['benchmark','ir_metrics','ir_categories','ir_cohorts','ir_documents'].includes(frame)){
      const article=el('article',{class:'card'},[el('h2',{text:'Source-reported evidence'})]);
      for(const record of result.population.records)article.append(el('p',{text:record.review_text}),el('button',{class:'link',text:'Inspect source →',attrs:{type:'button'},on:{click:()=>openRecord(record.review_id,frame)}}));
      $('insights-problems').append(article);
    }
    $('insights-error').textContent=meta.limitations.join(' ');
  }catch(error){if(request===explorerState.insightsRequest)$('insights-error').textContent=error.message;}
}

function renderHypothesis() {
  const h = explorerState.hypotheses?.hypotheses.find(h => h.hypothesis_id === $('hypothesis-select').value);
  if (!h) return;
  const content = $('hypothesis-content'); content.textContent = '';
  content.append(el('h3', {text: h.statement}), el('p', {class: 'muted', text: h.limitations}));
  const grid = el('div', {class: 'hypothesis-relations'});
  const table=el('table',{class:'comparison-table hypothesis-table'},[el('thead',{},[el('tr',{},[el('th',{text:'Evidence relationship'}),el('th',{text:'Review records'}),el('th',{text:'Inspect evidence'})])])]);
  const tbody=el('tbody');table.append(tbody);grid.append(table);
  for (const [relationship, data] of Object.entries(h.relationships)) {
    const examples=el('details',{},[el('summary',{text:`${data.examples.length} example excerpts`})]);
    const card = el('tr', {attrs: {'data-relationship': relationship}}, [
      el('td',{},[el('strong', {text: relationship === 'direct' ? 'Direct support' : humanize(relationship)}),el('p', {class: 'muted', text: `Categories: ${data.categories.map(r => `${humanize(r.value)} (${int(r.count)})`).join(', ') || 'No matching classifications'}`})]),
      el('td',{text:int(data.count)}),el('td',{},[inspectButton(data.selection, `${h.hypothesis_id} · ${relationship}`,'Open evidence'),examples]),
    ]);
    for (const [index,record] of data.examples.entries()) examples.append(el('blockquote', {}, [
      el('p', {text: record.evidence_excerpt || record.review_text.slice(0, 300)}),
      el('button', {class: 'cite-id', text: `Source ${index+1}`, attrs: {type: 'button',title:record.review_id}, on: {click: async () => {
        const body = openModal('Evidence record', record.review_id); body.append(recordView(record));
      }}}),
    ]));
    tbody.append(card);
  }
  content.append(grid, el('p', {class: 'muted', text: explorerState.hypotheses.limitation}));
}

document.addEventListener('DOMContentLoaded', () => {
  $('nav-evidence').addEventListener('click', () => { if (explorerState.result) showView('evidence'); else openLibrary({}); });
  $('nav-insights').addEventListener('click', openInsights);
  $('library-form').addEventListener('submit', event => { event.preventDefault(); explorerState.page = 0; loadLibrary(); });
  $('library-clear').addEventListener('click', () => openLibrary('review_ids' in explorerState.selection ? {review_ids: explorerState.selection.review_ids} : {}, explorerState.label));
  $('library-return').addEventListener('click', () => showView(currentThread() ? 'chat' : 'home'));
  $('library-ask').addEventListener('click', () => {
    if (!explorerState.result?.count) return;
    const selected=explorerState.selectedIds.size ? [...explorerState.selectedIds] : explorerState.result.review_ids;
    state.librarySelection = {review_ids: selected, ...(librarySelection().evidence_frame ? {evidence_frame:librarySelection().evidence_frame,filters:librarySelection().filters} : {})};
    showView('chat');
    $('topbar-context').hidden = false;
    $('topbar-context').textContent = `Investigating ${int(selected.length)} selected evidence records`;
    $('chat-input').value = 'What problems are reported in this selected evidence?';
    $('chat-input').focus();
  });
  $('insights-ask').addEventListener('click', () => showView(currentThread() ? 'chat' : 'home'));
  $('insights-form').addEventListener('submit', event => { event.preventDefault(); loadInsights(); });
  $('hypothesis-select').addEventListener('change', renderHypothesis);
  $('library-select-page').addEventListener('change',event=>{for(const record of explorerState.result?.records || []){if(event.target.checked)explorerState.selectedIds.add(record.review_id);else explorerState.selectedIds.delete(record.review_id);}updateLibrarySelection();});
});
