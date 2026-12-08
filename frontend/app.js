'use strict';
/* UC Intelligence — AI-first research frontend.
 * All research numbers come from the local API (SQL). Nothing is computed here
 * and no API key ever reaches the browser. Review text and model output are
 * treated as untrusted: rendered with textContent only, after redaction. */

/* ---------- static content ---------- */
const SUGGESTED = [
  'What are the biggest reported customer problems?',
  'What prevents customers from booking services again?',
  'What difficulties do customers face when selecting services?',
  'What evidence exists of household coordination problems?',
  'Why do customers use alternative service providers?',
  'What evidence contradicts our service-selection hypothesis?',
];

const ICONS = {
  arrowNE: 'M9 4h11v11h-2V7.4L5.4 19 4 17.6 15.6 6H9V4z',
  retry: 'M12 5V2L8 6l4 4V7a5 5 0 11-5 5H5a7 7 0 107-7z',
};

/* ---------- privacy redaction (mirrors backend.chatbot.redact) ---------- */
const RE_EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const RE_PHONE = /\+?\d[\d\s().-]{7,}\d/g;
const RE_DIGITS = /\b\d{6,}\b/g;
function redact(text, max) {
  if (!text) return '';
  let out = String(text).replace(RE_EMAIL, '[REDACTED_EMAIL]')
    .replace(RE_PHONE, '[REDACTED_PHONE]')
    .replace(RE_DIGITS, '[REDACTED_NUMBER]');
  return typeof max === 'number' ? out.slice(0, max) : out;
}

/* ---------- tiny DOM helpers (text nodes only, never markup) ---------- */
function el(tag, opts, kids) {
  const node = document.createElement(tag);
  if (typeof opts === 'string') node.className = opts;
  else if (opts && typeof opts === 'object') {
    if (opts.class) node.className = opts.class;
    if (opts.text !== undefined) node.textContent = String(opts.text);
    if (opts.title) node.title = opts.title;
    if (opts.style) node.style.cssText = opts.style;
    if (opts.attrs) for (const k of Object.keys(opts.attrs)) node.setAttribute(k, opts.attrs[k]);
    if (opts.on) for (const k of Object.keys(opts.on)) node.addEventListener(k, opts.on[k]);
    if (opts.disabled) node.disabled = true;
  }
  const list = kids === undefined ? [] : (Array.isArray(kids) ? kids : [kids]);
  for (const kid of list) if (kid) node.append(kid);
  return node;
}
function svgIcon(path, cls) {
  const NS = 'http://www.w3.org/2000/svg';
  const s = document.createElementNS(NS, 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('class', cls || 'ico');
  s.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS(NS, 'path');
  p.setAttribute('d', path);
  s.append(p);
  return s;
}
const $ = (id) => document.getElementById(id);

/* ---------- formatting (display only; numbers come from the API) ---------- */
const int = (n) => (typeof n === 'number' ? n.toLocaleString('en-US') : '—');
function pct(p) {
  if (p === null || p === undefined) return null;
  const v = Math.round(Number(p) * 100) / 100;
  let s = v.toFixed(2);
  if (s.indexOf('.') >= 0) s = s.replace(/0+$/, '').replace(/\.$/, '');
  return `${s}%`;
}
const humanize = (v) => String(v || '').replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
const sourceLabel = (s) => ({ google_play: 'Google Play Store', apple_app_store: 'Apple App Store' }[s] || s || 'Unknown source');
function dateLabel(iso) { return iso ? String(iso).slice(0, 10) : '—'; }

/* ---------- state ---------- */
const state = {
  view: 'home',
  dataset: null,
  datasetVersion: null,
  health: null,
  threads: [],
  currentId: null,
  pending: false,
  pendingQuestion: null,
  reviewCache: new Map(),
  highlightId: null,
  evidenceOpen: false,
  evidenceExpanded: false,
};
let threadSeq = 0;

/* ---------- API ---------- */
async function api(path, options) {
  const opts = options || {};
  const init = { method: opts.method || 'GET', headers: { Accept: 'application/json' } };
  if (state.datasetVersion) init.headers['X-UC-Dataset-Version'] = state.datasetVersion;
  if (opts.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(opts.body);
  }
  let res;
  try { res = await fetch(path, init); } catch (e) {
    throw new Error('Cannot reach the research API. Is the server running?');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* non-JSON error body */ }
  const version = res.headers.get('X-UC-Dataset-Version');
  if (res.status === 409 || (version && state.datasetVersion && state.datasetVersion !== version)) {
    throw new Error('A new dataset has been published. Refresh this page before continuing; existing evidence belongs to the prior version.');
  }
  if (version) state.datasetVersion = version;
  if (!res.ok) {
    let detail = '';
    if (data && typeof data.detail === 'string') detail = ` — ${data.detail}`;
    else if (data && data.detail) detail = ' — request rejected by the API.';
    throw new Error(`Request failed (${res.status})${detail}`);
  }
  return data;
}
async function getReview(id) {
  if (state.reviewCache.has(id)) return state.reviewCache.get(id);
  const rec = await api(`/api/reviews/${encodeURIComponent(id)}`);
  state.reviewCache.set(id, rec);
  return rec;
}

/* ---------- threads / view ---------- */
const currentThread = () => state.threads.find((t) => t.id === state.currentId) || null;
function threadMessages() { const t = currentThread(); return t ? t.messages : []; }
function newThread(title) {
  const t = { id: `t${++threadSeq}`, title: title || 'New conversation', messages: [] };
  state.threads.unshift(t);
  state.currentId = t.id;
  return t;
}
function startNewConversation() {
  const t = currentThread();
  if (t && t.messages.length === 0) state.threads = state.threads.filter((x) => x.id !== t.id);
  state.currentId = null;
  showView('home');
}
function showView(view) {
  const changed=state.view!==view;
  const wasDrawer=document.body.classList.contains('rail-open');
  state.view = view;
  document.body.dataset.view=view;
  $('view-home').hidden = view !== 'home';
  $('view-chat').hidden = view !== 'chat';
  $('view-evidence').hidden = view !== 'evidence';
  $('view-insights').hidden = view !== 'insights';
  $('view-pipeline').hidden = view !== 'pipeline';
  $('view-evaluation').hidden = view !== 'evaluation';
  $('btn-reset').hidden = view !== 'chat';
  $('nav-home').classList.toggle('is-active', view === 'home' || view === 'chat');
  $('nav-chat').classList.remove('is-active');
  $('nav-evidence').classList.toggle('is-active', view === 'evidence');
  $('nav-insights').classList.toggle('is-active', view === 'insights');
  $('nav-pipeline').classList.toggle('is-active', view === 'pipeline');
  $('nav-evaluation').classList.toggle('is-active', view === 'evaluation');
  $('topbar-title').textContent = ({home: 'Research Assistant', chat: 'Research conversation', evidence: 'Evidence Library', insights: 'Research Insights', pipeline: 'Discovery Pipeline', evaluation: 'Classification Evaluation'})[view];
  document.body.classList.remove('rail-open');
  if(view!=='chat'){$('evidence-toggle').hidden=true;document.body.classList.remove('evidence-open');}
  $('nav-scrim').hidden = true;
  if(wasDrawer)$('rail-toggle').focus();
  $('rail-toggle').setAttribute('aria-expanded', String(document.body.classList.contains('rail-collapsed') ? false : innerWidth >= 768));
  for (const item of document.querySelectorAll('.nav-item')) {
    if (item.classList.contains('is-active')) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  }
  render();
  if(changed)window.scrollTo({top:0,behavior:'instant'});
}

/* ---------- asking ---------- */
function lastContext() {
  if (state.librarySelection) return {library_scope: state.librarySelection};
  const msgs = threadMessages();
  for (let i = msgs.length - 1; i >= 0; i--) {
    const r = msgs[i].response;
    if (r) return r.active_filters || undefined;
  }
  return undefined;
}

async function ask(rawQuestion) {
  const question = String(rawQuestion || '').trim();
  if (!question || state.pending) return;
  let thread = currentThread();
  if (!thread) thread = newThread(question);
  if (thread.messages.length === 0) thread.title = question;
  thread.messages.push({ role: 'user', text: question });
  state.pending = true;
  state.pendingQuestion = question;
  if (state.view !== 'chat') showView('chat'); else render();
  const context = lastContext();
  try {
    const body = { question };
    if (context) body.context = context;
    const response = await api('/api/chat', { method: 'POST', body });
    thread.messages.push({ role: 'assistant', response });
    state.evidenceExpanded = false;
    state.librarySelection = null;
  } catch (err) {
    thread.messages.push({ role: 'assistant', error: err.message || String(err), question });
  } finally {
    state.pending = false;
    state.pendingQuestion = null;
    render();
    scrollStream();
  }
}

function retry(question) {
  const thread = currentThread();
  if (thread) thread.messages = thread.messages.filter((m) => !(m.error && m.question === question));
  ask(question);
}

function scrollStream() {
  const s = $('stream');
  // Keep the start of the new research document visible, not just its footnotes.
  const lastAnswer = s.querySelector('.answer:last-of-type, .state-card.loading');
  if (lastAnswer) lastAnswer.scrollIntoView({behavior: 'instant', block: 'start'});
}

/* ---------- homepage ---------- */
function buildSuggested() {
  const grid = $('suggested-grid');
  grid.textContent = '';
  for (const q of SUGGESTED) {
    grid.append(el('button', {
      class: 'suggested',
      attrs: { type: 'button' },
      on: { click: () => ask(q) },
    }, [el('span', { text: q }), svgIcon(ICONS.arrowNE)]));
  }
}

function sourceTiles(c, action) {
  return c.frames.filter(f=>f.id!=='app_reviews').map(f=>el('button',{class:'source-tile',attrs:{type:'button','data-source':f.id},disabled:!f.available,on:{click:()=>action ? action(f) : openLibrary(f.selection,f.display_name)}},[
    el('div',{class:'tile-type',text:humanize(f.evidence_type)}),el('div',{class:'tile-head'},[el('span',{class:'tile-title',text:f.display_name}),el('strong',{class:'tile-count',text:f.available?int(f.record_count):'—'})]),
    el('p',{class:'tile-note',text:!f.available?'Unavailable in this build':f.classification.classified!==null?`${int(f.classification.classified)} classified · ${int(f.record_count)} records`:'Structured evidence · separate source frame'}),
  ]));
}

function renderEvaluationFeature(target,e){
  target.replaceChildren();
  if(!e?.available){target.append(el('p',{text:'Classification Evaluation is unavailable in this build.'}));return;}
  const open=()=>{showView('evaluation');loadClassificationEvaluation();};
  target.append(el('div',{class:'section-head'},[el('h2',{text:'Classification Evaluation'}),el('button',{class:'link',text:'Explore evaluation →',attrs:{type:'button'},on:{click:open}})]));
  const kpis=el('div',{class:'evaluation-kpis'});
  for(const [label,value,note] of [
    ['Evaluation Sample',int(e.reference_records),'reference records'],
    ['Classification Agreement',pct(e.overall_agreement.agreement*100),`${e.overall_agreement.agreed}/${e.overall_agreement.compared} comparable fields`],
    ['Evidence Matching',`${e.evidence_grounding.exact_matches}/${e.evidence_grounding.references}`,'literal reference excerpt matches'],
  ])kpis.append(el('button',{attrs:{type:'button'},on:{click:open}},[el('span',{text:label}),el('strong',{text:value}),el('span',{text:note})]));
  target.append(kpis,el('p',{text:'AI-assisted supplied references · not independently validated accuracy. Literal matching is not semantic correctness.'}));
}

function renderDatasetCards() {
  const d = state.dataset;
  const total = $('stat-total');
  const sources = $('stat-sources');
  const meta = $('stat-dataset');
  if (!d) return;
  if(d.research_catalog){
    const c=d.research_catalog;
    total.replaceChildren(el('div',{class:'rail-label',text:'Customer review records'}),el('button',{class:'metric-lg',text:int(c.customer_review_records),attrs:{type:'button','aria-label':'Browse all customer review records'},on:{click:()=>openLibrary({evidence_frame:'customer_reviews'},'Customer reviews · app stores and Trustpilot')}}),el('p',{class:'muted',text:'App stores + Trustpilot. Records, not unique customers.'}));
    sources.replaceChildren(el('div',{class:'headline-sm',text:'Review platforms'}));
    for(const f of c.frames.filter(f=>['google_play','apple_app_store','trustpilot'].includes(f.id)))sources.append(el('button',{class:'stat-row',attrs:{type:'button'},on:{click:()=>openLibrary(f.selection,f.display_name)}},[el('span',{text:f.display_name}),el('strong',{text:int(f.record_count)})]));
    $('home-source-grid').replaceChildren(...sourceTiles(c));
    renderEvaluationFeature($('home-evaluation'),c.classification_evaluation);
    meta.replaceChildren(el('p',{class:'muted',text:c.review_total_definition}),el('p',{class:'muted',text:'Independent human-validation coverage is separate from assisted reference agreement. Classifications remain provisional.'}));
    $('rail-total').textContent=`${int(c.customer_review_records)} customer reviews`;
    $('rail-last-review').textContent=`${c.frames.filter(f=>f.id!=='app_reviews'&&f.available).length} source collections · reference evaluation available`;
    $('rail-version').textContent=d.dataset_version;
    return;
  }

  total.textContent = '';
  total.append(
    el('div', { class: 'rail-label', text: 'Classified reviews' }),
    el('div', { class: 'metric-lg', text: int(d.total_reviews) }),
    el('div', { class: 'muted', text: 'Distinct exported review records — not unique customers.' }),
    el('div', { class: 'mono', text: d.dataset_version || '—' })
  );

  sources.textContent = '';
  sources.append(el('div', { class: 'headline-sm', text: 'Source coverage' }));
  const counts = d.source_counts || {};
  for (const key of Object.keys(counts)) {
    sources.append(el('div', { class: 'stat-row' }, [
      el('span', { text: sourceLabel(key) }),
      el('span', { class: 'mono', text: `${int(counts[key])} reviews` }),
    ]));
  }
  const range = d.review_date_range || [];
  sources.append(el('div', { class: 'kv' }, [
    el('dt', { text: 'Review window' }),
    el('dd', { class: 'mono', text: `${dateLabel(range[0])} → ${dateLabel(range[1])}` }),
  ]));

  meta.textContent = '';
  meta.append(el('div', { class: 'headline-sm', text: 'Dataset' }));
  const ratings = (d.rating_distribution || []).map((r) => `${r.value}★ ${int(r.count)}`).join(' · ');
  const rows = [
    ['Dataset version', d.dataset_version, true],
    ['Last review', dateLabel(range[1]), true],
    ['Research tags', int(d.distinct_research_tags)],
    ['Evidence rows', int(d.evidence_rows)],
    ['Ratings', ratings],
    ['Human-validated reviews', int(d.human_reviewed_reviews)],
  ];
  for (const row of rows) {
    meta.append(el('div', { class: 'kv' }, [
      el('dt', { text: row[0] }),
      el('dd', row[2] ? { class: 'mono', text: row[1] || '—' } : { text: row[1] || '—' }),
    ]));
  }
  meta.append(el('p', { class: 'muted', text: 'Classifications are provisional and not independently human-validated.' }));

  $('rail-version').textContent = d.dataset_version || '—';
  $('rail-total').textContent = `${int(d.total_reviews)} classified reviews`;
  $('rail-last-review').textContent = `last review ${dateLabel(range[1])}`;
}

async function loadDataset() {
  try {
    state.dataset = await api('/api/dataset');
    if (state.dataset.public_release && !$('public-release-notice')) {
      const release = state.dataset.public_release;
      const automatic=release.privacy_status==='automated_risk_screened_exceptions_withheld';
      document.querySelector('main').prepend(el('details', {class:'scope-banner',attrs:{id:'public-release-notice'}}, [el('summary',{text:'Research coverage & dataset limitations'}),el('p',{text:automatic?
        `Public release: ${int(release.automatically_released_text_records)} automatically screened statements; ${int(release.withheld_text_records)} exceptions withheld. Local de-identification is not human approval or guaranteed anonymization. All ${int(release.total_review_records)} classification records remain in analytical denominators. Dates have month precision.`:
        `Public release: ${int(release.approved_text_records)} approved review texts; ${int(release.withheld_text_records)} withheld pending privacy review. Analytical denominators retain all ${int(release.total_review_records)} classified records. IDs are public pseudonyms; dates have month precision.`})]));
    }
    renderDatasetCards();
    if(state.dataset.evidence_coverage && !state.dataset.research_catalog){
      const c=state.dataset.evidence_coverage;
      $('stat-total').append(el('p',{class:'muted',text:`${int(c.approved_public_statements)} released public statements · ${int(c.withheld_statements)} withheld`}));
      $('rail-total').textContent=`${int(c.classified_reviews)} classified · ${int(c.approved_public_statements)} public`;
    }
    const n = state.dataset.research_catalog?.customer_review_records ?? state.dataset.total_reviews;
    $('chip-reviews').textContent = `${int(n)} customer reviews`;
    if (!state.dataset.human_reviewed_reviews) $('chip-provisional').hidden = false;
  } catch (err) {
    for (const id of ['stat-total', 'stat-sources', 'stat-dataset']) {
      const card = $(id);
      card.textContent = '';
      card.append(
        el('div', { class: 'section-label', text: 'Dataset unavailable' }),
        el('p', { class: 'empty', text: err.message }),
        el('button', {
          class: 'btn-ghost', text: 'Retry', attrs: { type: 'button' },
          on: { click: loadDataset },
        })
      );
    }
  }
  try {
    state.health = await api('/api/health');
    const g = state.health.gemini || {};
    if (g.configured && g.model) {
      $('chip-gemini').textContent = `Gemini ${g.model}`;
      $('chip-gemini').hidden = false;
    }
  } catch (err) { /* health is cosmetic */ }
}

/* ---------- conversation rendering ---------- */
function filterPills(filters) {
  const group = el('div', { class: 'filter-group' });
  for (const k of Object.keys(filters || {})) {
    const v = filters[k];
    const value = Array.isArray(v) ? v.join(', ') : String(v);
    group.append(el('span', { class: 'pill' }, [
      el('span', { class: 'k', text: `${humanize(k)}:` }),
      el('span', { text: humanize(value) }),
    ]));
  }
  return group;
}

function metricBlock(r) {
  const status = r.status;
  if (status === 'unavailable') {
    return el('div', { class: 'metric-card metric-warn' }, [
      el('div', { class: 'sub', text: 'Value not available' }),
      el('div', { class: 'metric-line' }, [
        el('span', { class: 'metric-lg', text: 'Unavailable' }),
        el('span', { class: 'metric-unit', text: 'not recorded anywhere in this dataset' }),
      ]),
      el('div', { class: 'metric-note', text: 'The requested measurement is unavailable. Missing information must not be interpreted as a zero rate.' }),
    ]);
  }
  if (status === 'empty_scope') {
    return el('div', { class: 'metric-card metric-warn' }, [
      el('div', { class: 'sub', text: 'Empty comparison population' }),
      el('div', { class: 'metric-line' }, [
        el('span', { class: 'metric-lg', text: '—' }),
        el('span', { class: 'metric-unit', text: 'no reviews match the requested scope, so no percentage is defined' }),
      ]),
    ]);
  }
  if (r.distribution && r.numerator === null) {
    return el('div', { class: 'metric-card' }, [
      el('div', { class: 'sub', text: 'Comparison population' }),
      el('div', { class: 'metric-lg', text: `${int(r.denominator)} review records` }),
      el('p', { class: 'muted', text: 'Counts below are backend-provided category frequencies, not measured retention rates.' }),
    ]);
  }
  const p = pct(r.percentage);
  const isZero = status === 'zero';
  const kids = [
    el('div', { class: 'sub', text: isZero ? 'Zero matching reviews' : 'Finding' }),
    el('div', { class: 'metric-line' }, [
      el('span', { class: 'metric-lg', text: int(r.numerator) }),
      el('span', {
        class: 'metric-unit',
        text: `of ${int(r.denominator)} review records${p ? ` · ${p}` : ''}`,
      }),
    ]),
  ];
  if (isZero) {
    kids.push(el('div', { class: 'metric-note muted', text: 'Observable zero: the query ran against the dataset and no review matched. This is not the same as unavailable data.' }));
  }
  return el('div', { class: isZero ? 'metric-card metric-zero' : 'metric-card' }, kids);
}

function distributionBlock(distribution) {
  const wrap = el('div', { class: 'dist' });
  const rows = (distribution || []).filter((x) => x && typeof x.count === 'number' && !['unknown', 'unavailable', 'unclassified', 'missing', 'unspecified', '', null].includes(x.value));
  if (!rows.length) return null;
  const max = rows.reduce((m, x) => Math.max(m, x.count), 0) || 1;
  wrap.append(el('div', { class: 'sub', text: 'Distribution' }));
  rows.forEach((row, i) => {
    const bar = el('div', { class: i === 0 ? 'dist-fill' : 'dist-fill accent' });
    bar.style.width = `${Math.max(4, Math.round((row.count / max) * 100))}%`;
    wrap.append(el('div', { class: 'dist-row' }, [
      el('div', { class: 'dist-top' }, [
        el('span', { text: humanize(row.value) }),
        el('span', { text: int(row.count) }),
      ]),
      el('div', { class: 'dist-bar' }, [bar]),
    ]));
  });
  return wrap;
}

function customerProblemsBlock(population) {
  const block = el('section', {class: 'customer-problems'}, [el('h3', {text: 'Identified customer problems'}),
    el('p', {class: 'muted', text: `Scope denominator: ${int(population.denominator)} review records. ${population.definition}`})]);
  const more = el('details', {class: 'complete-distribution'}, [el('summary', {text: 'Complete problem distribution'})]);
  population.problems.forEach((problem, index) => {
    const row = analyticalRow(humanize(problem.value), problem, () => openMatching(problem.matching_review_ids));
    (index < 6 ? block : more).append(row);
  });
  if (population.problems.length > 6) block.append(more);
  for (const row of population.coverage) block.append(el('p', {class: 'classification-coverage muted',
    text: `Classification coverage — ${humanize(row.value || 'missing')}: ${int(row.count)} of ${int(row.denominator)} (${pct(row.percentage)}); not an identified customer problem.`}));
  return block;
}

// Shared analytical component: SQL counts/denominators retained; width is visual only.
function analyticalRow(label, row, onClick) {
  const text = `${label}: ${int(row.count)} of ${int(row.denominator)} (${pct(row.percentage) || 'unavailable'})`;
  const labelNode = el(onClick ? 'button' : 'div', {class:'bar-label', attrs: onClick ? {type:'button', 'aria-label':text, title:text} : {title:text}}, [
    el('span', {text:label}), el('span', {class:'bar-value'}, [el('strong', {text:int(row.count)}), ` / ${int(row.denominator)} · ${pct(row.percentage) || '—'}`]),
  ]);
  if (onClick) labelNode.addEventListener('click',onClick);
  return el('div', {class:row.is_missing_classification ? 'missing-classification' : 'problem-row'}, [labelNode,
    el('div',{class:'dist-bar',attrs:{'aria-hidden':'true'}},[el('div',{class:'dist-fill',style:`width:${Math.max(0,Math.min(100,row.percentage || 0))}%`})]),
  ]);
}

function citationList(items, className) {
  const block = el('div', { class: className });
  block.append(el('div', { class: 'evidence-head', text: className.indexOf('contra') >= 0 ? 'Contradictory Evidence' : 'Supporting Citations' }));
   for (const [index, item] of items.entries()) {
    const id = item.review_id;
    const line = el('p', { class: 'cite' }, [`“${redact(item.excerpt, 300)}”`]);
    if (id) {
      line.append(el('button', {
        class: 'cite-id', text: `Source ${index + 1}`, attrs: { type: 'button', 'aria-label': `Open review ${id}`, title:id },
        on: { click: () => openRecord(id) },
      }));
    }
    block.append(line);
  }
  return block;
}

function corpusAnswerCard(r){
  const card=el('article',{class:'answer corpus-answer',attrs:{'data-answer-mode':'corpus'}});
  card.append(el('p',{class:'prose',text:r.answer}));
  if(r.source_summary)card.append(inspectButton(r.source_summary.selection,r.source_summary.display_name,'Browse source records →'));
  if(r.research_catalog){
    const grid=el('div',{class:'source-grid'});grid.append(...sourceTiles(r.research_catalog));card.append(grid);
  }
  if(r.evaluation)renderEvaluationFeature(card.appendChild(el('section',{class:'evaluation-feature'})),r.evaluation);
  const citations=el('div',{class:'inline-citations'});
  const citeRecords=[...(r.corpus_results || []).flatMap(result=>result.records.slice(0,1)),...(r.supporting_reviews || [])].filter((record,index,all)=>all.findIndex(x=>x.review_id===record.review_id)===index).slice(0,6);
  for(const [i,record] of citeRecords.entries())citations.append(el('button',{class:'cite-id',text:`${i+1} · ${humanize(record.source)}`,attrs:{type:'button','data-citation-frame':record.frame,'data-citation-id':record.review_id},on:{click:()=>openRecord(record.review_id,record.frame)}}));
  if(citations.childNodes.length)card.append(citations);
  for(const result of r.corpus_results || []){
    const section=el('section',{class:'source-result'},[el('div',{class:'section-head'},[el('h3',{text:result.label}),inspectButton(result.selection,result.label,`${int(result.numerator)} records →`)]),el('p',{class:'muted',text:`${int(result.numerator)} matching records / ${int(result.denominator)} source records. ${result.definition}`})]);
    if(result.rows?.length)section.append(sqlBars({rows:result.rows.slice(0,10)},row=>{
      const selection={...result.selection,review_ids:row.evidence_ids || result.evidence_ids};
      if(!row.evidence_ids && result.group_by)selection.filters={...selection.filters,[result.group_by]:row.value};
      openLibrary(selection,`${result.label} · ${humanize(row.value)}`);
    }));
    if(['benchmark','ir_metrics','ir_categories','ir_cohorts','ir_documents'].includes(result.frame)){
      const records=el('details',{class:'source-records'},[el('summary',{text:'Reported findings and source references'})]);
      for(const record of result.records || [])records.append(el('article',{class:'source-record-preview'},[el('p',{text:record.review_text}),el('button',{class:'link',text:'Inspect source record →',attrs:{type:'button'},on:{click:()=>openRecord(record.review_id,record.frame)}})]));
      section.append(records);
    }
    card.append(section);
  }
  if((r.supporting_reviews || []).length)card.append(el('button',{class:'link',text:'Open evidence drawer →',attrs:{type:'button'},on:{click:()=>{state.evidenceOpen=true;renderEvidence();}}}));
  const details=el('details',{class:'research-details limitations'},[el('summary',{text:'Methodology, query details & limitations'})]);
  for(const text of r.limitations || [])if(typeof text==='string'&&text.trim())details.append(el('p',{class:'muted',text}));
  details.append(el('pre',{class:'research-trace',text:JSON.stringify((r.corpus_results || []).map(x=>({frame:x.frame,provenance:x.sql_provenance})),null,2)}));card.append(details);
  return card;
}

function answerCard(msg) {
  if(msg.response?.answer_type==='corpus')return corpusAnswerCard(msg.response);
  const card = el('article', { class: 'answer' });

  if (msg.error) {
    const box = el('div', { class: 'state-card error' }, [
      el('div', { class: 'badge badge-error', text: 'Request failed' }),
      el('div', { class: 'state-title', text: 'The assistant could not answer this question' }),
      el('p', { class: 'empty', text: msg.error }),
      el('div', { class: 'followups' }, [
        el('button', {
          class: 'btn-ghost', text: 'Retry', attrs: { type: 'button' },
          on: { click: () => retry(msg.question) },
        }),
      ]),
    ]);
    card.append(box);
    return card;
  }

  const r = msg.response;
  const status = r.status;

  /* badge row */
  const badges = [];
  if (status === 'retrieval_error') badges.push(el('span', { class: 'badge badge-warn', text: 'Research service interrupted' }));
  else if (status === 'insufficient_evidence') badges.push(el('span', { class: 'badge badge-warn', text: 'Insufficient evidence' }));
  else if (status === 'privacy_withheld') badges.push(el('span', {class:'badge badge-warn',text:'Customer statements withheld — classification counts available'}));
  else if (status === 'privacy_limited') badges.push(el('span', {class:'badge badge-warn',text:'Search limited to released statements'}));
  else if (status === 'unavailable') badges.push(el('span', { class: 'badge badge-warn', text: 'Unavailable information' }));
  else if (status === 'zero') badges.push(el('span', { class: 'badge', text: 'Zero matching reviews' }));
  else if (status === 'empty_scope') badges.push(el('span', { class: 'badge badge-warn', text: 'Empty comparison population' }));
  else badges.push(el('span', { class: 'badge', text: ({conversation: 'Research assistant', dataset_summary: 'Dataset facts',
    qualitative: 'Evidence-grounded research', comparison: 'Population comparison', exploration: 'Evidence exploration', hypothesis: 'Research hypotheses'})[r.answer_type] || 'Structured finding' }));
  if (r.response_mode === 'evidence_only_fallback') {
    const reason=r.diagnostics?.outcome || r.gemini?.error;
    const labels={no_approved_public_evidence:'No released supporting statements available',
      insufficient_evidence:'Insufficient supporting evidence for synthesis'};
    badges.push(el('span', { class: 'badge badge-warn', text: labels[reason] || 'Research synthesis unavailable — available evidence shown' }));
  }
  card.append(el('div', { class: 'filter-group' }, badges));

  /* title */
  const title = r.title || (r.intent ? humanize(r.intent) : '');
  if (title) card.append(el('h2', { class: 'answer-title', text: title }));

  if (status === 'insufficient_evidence') {
    card.append(el('div', { class: 'state-card warn' }, [
      el('p', { class: 'prose', text: r.answer }),
    ]));
  } else {
    const hasProblemResults = (r.quantitative_results || []).some(result => result.customer_problems);
    if (!hasProblemResults && r.answer_type !== 'dataset_summary' && (r.numerator !== null && r.numerator !== undefined || r.distribution || status === 'unavailable' || status === 'empty_scope')) card.append(metricBlock(r));
    if (r.intent === 'beauty_selection_adjacent_h1') {
      card.append(el('p', { class: 'metric-note', text: 'Selection-adjacent evidence: related to the hypothesis, not direct proof of service-selection difficulty.' }));
    }
    if (r.answer) card.append(el('p', { class: 'prose', text: r.answer }));
    const dist = hasProblemResults ? null : distributionBlock(r.distribution);
    if (dist) card.append(dist);
  }

  const kindLabels = {observed: 'Customer statement', interpretation: 'Research interpretation', hypothesis: 'Product hypothesis', missing: 'Missing information'};
  if (r.answer_type !== 'comparison') for (const result of r.quantitative_results || []) {
    if (result.customer_problems) card.append(customerProblemsBlock(result.customer_problems));
  }
  const technical = el('details', {class: 'limitations research-details'}, [el('summary', {text: 'Research Details'})]);
  const seenFindings = new Set([String(r.answer || '').trim().toLowerCase()]);
  for (const finding of r.findings || []) {
    const key = String(finding.text || '').trim().toLowerCase();
    if (!key || seenFindings.has(key)) continue;
    seenFindings.add(key);
    const section = el('div', { class: 'evidence-block' }, [
      el('div', { class: 'sub', text: kindLabels[finding.kind] || 'Research finding' }),
      el('p', { class: 'prose', text: finding.text }),
    ]);
    const references = finding.review_ids || [];
    const additional = el('details', {class: 'finding-references'}, [el('summary', {text: 'More cited evidence'})]);
    references.forEach((id, index) => {
      const button = el('button', {class: 'cite-id', text: `Review ${index + 1}`,
        attrs: {type: 'button', title: id, 'aria-label': `Open review ${id}`}, on: {click: () => openRecord(id)}});
      (index < 2 ? section : additional).append(button);
    });
    if (references.length > 2) section.append(additional);
    card.append(section);
  }
  if (r.answer_type === 'comparison') {
    const overview = el('section', {class: 'comparison-overview'}, [el('div', {class: 'sub', text: 'Comparable classified populations'})]);
    const table = el('table', {class:'comparison-table'}, [el('thead',{},[el('tr',{},[el('th',{text:'Population'}),el('th',{text:'Review records'}),el('th',{text:'Evidence'})])])]);
    const tbody = el('tbody'); table.append(tbody); overview.append(table);
    for (const result of r.quantitative_results || []) {
      if ((result.match_basis || '').startsWith('adjacent_')) continue;
      tbody.append(el('tr',{},[el('td',{text:humanize(result.label)}),el('td',{text:int(result.numerator)}),el('td',{},[el('button',{class:'link',text:'Inspect',on:{click:()=>openMatching(result.matching_review_ids)}})])]));
      const known = (result.distribution_rates || []).filter(row => !row.is_missing_classification);
      const distribution = el('div',{class:'dist'},[el('h3',{text:humanize(result.label)})]);
      for (const row of known.slice(0, 3)) distribution.append(analyticalRow(humanize(row.value),row));
      overview.append(distribution);
      const missing = (result.distribution_rates || []).filter(row => row.is_missing_classification);
      for (const row of missing) overview.append(el('p', {class: 'muted', text:
        `Missing classification: ${int(row.count)} of ${int(row.denominator)} records; not a reported customer problem.`}));
      if (result.customer_problems) overview.append(el('details', {class: 'complete-distribution'}, [
        el('summary', {text: `${humanize(result.label)} · complete problem distribution and exact records`}), customerProblemsBlock(result.customer_problems),
      ]));
    }
    card.insertBefore(overview, card.querySelector('.evidence-block'));
  }
  for (const result of r.quantitative_results || []) {
    if (typeof result.numerator !== 'number') continue;
    const section = el('section', {class: 'research-result'}, [
      el('div', {class: 'sub', text: `${result.result_id} · ${result.label}`}),
      el('p', {class: 'muted', text: humanize(result.match_basis)}),
      el('p', {class: 'prose', text: `${int(result.numerator)} matching review records within a scope of ${int(result.denominator)} records.`}),
    ]);
    if (typeof result.text_match_count === 'number') section.append(el('p', {
      class: 'muted', text: `${int(result.text_match_count)} literal text-search matches within this hybrid population. Other matches come from existing classifications.`,
    }));
    if (result.distribution && result.distribution.length) section.append(distributionBlock(result.distribution));
    const terms = (result.criteria || {}).terms || [];
    const scoped = (result.criteria || {}).filters || {};
    if (Object.keys(scoped).length) section.append(filterPills(scoped));
    if (terms.length) section.append(el('p', {class: 'muted', text: `Text criteria (any variation): ${terms.join(' · ')}`}));
    if (result.matching_review_ids.length) section.append(el('button', {
      class: 'btn-ghost', text: `Inspect ${result.result_id} matching records`, attrs: {type: 'button'},
      on: {click: () => openMatching(result.matching_review_ids)},
    }));
    technical.append(section);
  }

  /* provenance */
  const hasNum = r.numerator_filters && Object.keys(r.numerator_filters).length;
  const hasScope = r.denominator_scope && Object.keys(r.denominator_scope).length;
  if (hasNum || hasScope) {
    const prov = el('div', { class: 'filters' });
    if (hasNum) {
      prov.append(el('div', { class: 'filter-group' }, [el('span', { class: 'filter-key', text: 'Counted on' }), filterPills(r.numerator_filters)]));
    }
    if (hasScope) {
      prov.append(el('div', { class: 'filter-group' }, [el('span', { class: 'filter-key', text: 'Scope' }), filterPills(r.denominator_scope)]));
    }
    technical.append(prov);
  }

  /* evidence */
  const supporting = r.supporting_reviews || [];
  const contradictory = r.contradictory_evidence || [];
  if (supporting.length || contradictory.length) card.append(el('button', {class:'link',text:`Explore ${supporting.length + contradictory.length} cited excerpts →`,attrs:{type:'button'},on:{click:()=>{state.evidenceOpen=true;renderEvidence();}}}));

  const ids = r.matching_review_ids || [];
  if (ids.length && r.answer_type !== 'dataset_summary') {
    card.append(el('div', { class: 'followups' }, [
      el('button', {
        class: 'btn-ghost', attrs: { type: 'button' },
        text: r.quantitative_results ? `View all ${int(ids.length)} retrieved records` : `View all ${int(ids.length)} matching reviews`,
        on: { click: () => openMatching(ids) },
      }),
    ]));
  }

  /* footer: count unit + gemini metadata */
  const foot = el('div', { class: 'answer-foot' });
  if (r.count_unit) foot.append(el('div', { class: 'foot-line', text: `Count unit: ${r.count_unit}` }));
  if (r.dataset_version) foot.append(el('div', { class: 'foot-line mono', text: r.dataset_version }));
  const g = r.gemini || {};
  const gem = [`mode: ${r.response_mode}`];
  if (g.model) gem.push(g.model);
  if (typeof g.latency_ms === 'number') gem.push(`${int(g.latency_ms)} ms`);
  if (g.error) gem.push(`fallback after: ${g.error}`);
  if (r.diagnostics?.outcome) gem.push(`processing status: ${r.diagnostics.outcome}`);
  foot.append(el('div', { class: 'foot-line', text: gem.join(' · ') }));
  if (r.answer_type !== 'conversation') {
    technical.append(foot);
    if (r.research_plan) technical.append(el('p', {class: 'muted', text:
      `Investigation: ${r.research_plan.map(p => p.topic).join(' → ')}. Retrieval rounds: ${(r.retrieval_operations || []).length}. Exact results are linked to their matching records in these details.`}));
    if (r.retrieval_operations) technical.append(el('pre', {class: 'research-trace', text: JSON.stringify(r.retrieval_operations, null, 2)}));
    card.append(technical);
  }

  /* limitations */
  if ((r.important_limitations || []).length) card.append(el('section', {class: 'important-limitations'}, [
    el('div', {class: 'sub', text: 'Important evidence limitations'}),
    ...r.important_limitations.map(text => el('p', {class: 'muted', text})),
  ]));
  function limitationTexts(value) {
    if (typeof value === 'string') return value.trim() ? [value.trim()] : [];
    if (value && typeof value === 'object') return Object.values(value).flatMap(limitationTexts);
    return [];
  }
  const lims = [...new Set(limitationTexts(r.limitations))];
  if (lims.length) {
    const details = el('details', { class: 'limitations' });
    const summary = el('summary', { text: `Research limitations (${lims.length})` });
    const list = el('ul');
    for (const l of lims) list.append(el('li', { text: String(l) }));
    details.append(summary, list);
    details.open = !!msg.limitationsOpen;
    details.addEventListener('toggle', () => { msg.limitationsOpen = details.open; });
    card.append(details);
  }

  /* follow-ups */
  const followups = (r.suggested_followups || []).filter(Boolean);
  if (followups.length) {
    const wrap = el('div', { class: 'followups' });
    wrap.append(el('span', { class: 'filter-key', text: 'Follow-ups' }));
    for (const q of followups) {
      wrap.append(el('button', {
        class: 'followup', text: q, attrs: { type: 'button' },
        on: { click: () => ask(q) },
      }));
    }
    card.append(wrap);
  }
  return card;
}

function loadingCard() {
  return el('div', { class: 'state-card loading' }, [
    el('div', { class: 'filter-group' }, [el('span', { class: 'badge', text: 'Analysing evidence…' })]),
    el('p', { class: 'empty', text: 'Running the deterministic query, then drafting the answer.' }),
    el('div', { class: 'load-bars' }, [
      el('div', { class: 'sk', style: 'height:20px;width:55%' }),
      el('div', { class: 'sk', style: 'height:72px' }),
      el('div', { class: 'sk', style: 'height:96px' }),
    ]),
  ]);
}

function renderStream() {
  const stream = $('stream');
  stream.textContent = '';
  const msgs = threadMessages();
  if (!msgs.length && !state.pending) {
    stream.append(el('div', { class: 'state-card warn' }, [
      el('div', { class: 'state-title', text: 'Start a research conversation' }),
      el('p', { class: 'empty', text: 'Ask a question below, or start a new conversation from the sidebar.' }),
      el('div', { class: 'followups' }, [
        ...SUGGESTED.slice(0, 3).map((q) => el('button', {
          class: 'followup', text: q, attrs: { type: 'button' },
          on: { click: () => ask(q) },
        })),
      ]),
    ]));
  }
  for (const m of msgs) {
    if (m.role === 'user') stream.append(el('div', { class: 'bubble', text: m.text }));
    else stream.append(answerCard(m));
  }
  if (state.pending) stream.append(loadingCard());
}

function renderThreads() {
  const list = $('thread-list');
  list.textContent = '';
  const threads = state.threads.filter((t) => t.messages.length);
  $('nav-chat').hidden = !threads.length;
  if (!threads.length) {
    list.append(el('p', { class: 'empty', text: 'No conversations yet.' }));
    return;
  }
  for (const t of threads) {
    list.append(el('button', {
      class: t.id === state.currentId ? 'thread-item is-active' : 'thread-item',
      text: t.title.length > 72 ? `${t.title.slice(0, 72)}…` : t.title,
      attrs: { type: 'button' },
      on: { click: () => { state.currentId = t.id; showView('chat'); scrollStream(); } },
    }));
  }
}

function evidenceCard(item, kind, index = 0) {
  const id = item.review_id;
  const card = el('div', {
    class: `ev-card${kind === 'contra' ? ' contra' : ''}${state.highlightId === id ? ' is-highlight' : ''}`,
    attrs: id ? { id: `ev-${id}` } : {},
  });
  const meta = el('div', { class: 'ev-meta' });
  if (id) {
    meta.append(el('button', {
      class: 'ev-id', text: `${kind === 'contra' ? 'Contradictory source' : 'Source'} ${index + 1}`, attrs: { type: 'button', 'aria-label': `Open review ${id}`, title:id },
      on: { click: () => openRecord(id,item.frame) },
    }));
  }
  meta.append(el('span', {
    class: 'ev-src',
    text: [sourceLabel(item.source), dateLabel(item.review_date), item.rating ? `${item.rating}★` : null]
      .filter(Boolean).join(' · '),
  }));
  card.append(meta);
  card.append(el('p', { class: 'ev-excerpt', text: item.text_release_status==='derived_only_no_customer_text' ? `Derived evidence: ${item.review_text}` : `“${redact(item.excerpt, 300)}”` }));
  const tags = el('div', { class: 'tags' });
  card.append(tags);
  if (id && !item.frame) {
    getReview(id).then((rec) => {
      meta.querySelector('.ev-src').textContent = [sourceLabel(rec.source),
        dateLabel(rec.review_date), rec.rating ? `${rec.rating}★` : null]
        .filter(Boolean).join(' · ');
      const values = [].concat(rec.research_tags || []);
      if (!values.length) return;
      tags.textContent = '';
      for (const v of values.slice(0, 6)) tags.append(el('span', { class: 'tag', text: humanize(v) }));
    }).catch(() => { tags.textContent = ''; });
  }
  return card;
}

function renderEvidence() {
  const list = $('ev-list');
  const count = $('ev-count');
  const viewAll = $('btn-view-all');
  list.textContent = '';
  const msgs = threadMessages();
  let latest = null;
  for (let i = msgs.length - 1; i >= 0; i--) {
    if (msgs[i].role === 'assistant' && msgs[i].response) { latest = msgs[i].response; break; }
  }
  const hideEvidence = latest && ['conversation', 'dataset_summary'].includes(latest.answer_type);
  $('evidence-toggle').hidden = state.view !== 'chat' || !latest || !!hideEvidence;
  $('evidence-toggle').setAttribute('aria-expanded', String(state.evidenceOpen));
  document.body.classList.toggle('evidence-open', state.view === 'chat' && state.evidenceOpen && !hideEvidence);
  document.querySelector('.evidence-col').hidden = !!hideEvidence;
  document.querySelector('.chat-grid').classList.toggle('no-evidence', !!hideEvidence);
  if (!latest) {
    count.textContent = 'No answer yet';
    viewAll.hidden = true;
    list.append(el('p', { class: 'empty', text: 'Ask a question to collect supporting evidence here.' }));
    return;
  }
  const ids = latest.matching_review_ids || [];
  const supporting = latest.supporting_reviews || [];
  const contradictory = latest.contradictory_evidence || [];
  count.textContent = ids.length
    ? `${int(ids.length)} ${latest.quantitative_results ? 'retrieved records across searched populations' : 'matching reviews'} · ${int(supporting.length)} cited excerpts`
    : 'No matching review IDs for this answer';
  viewAll.hidden = !ids.length;
  viewAll.textContent = ids.length ? `View all ${int(ids.length)}` : 'View all matching';

  if (!supporting.length && !contradictory.length) {
    list.append(el('p', {
      class: 'empty',
      text: ids.length
        ? 'No excerpts were sampled for this answer — open the matching reviews to inspect them directly.'
        : 'This answer returned no supporting excerpts.',
    }));
    return;
  }
  const excerpts=[...supporting.map(item=>({item,kind:'support'})),...contradictory.map(item=>({item,kind:'contra'}))];
  const shown=state.evidenceExpanded ? excerpts : excerpts.slice(0,3);
  shown.forEach(({item,kind},index)=>list.append(evidenceCard(item,kind,index)));
  if (excerpts.length>3) list.append(el('button',{class:'btn-ghost',text:state.evidenceExpanded ? 'Show fewer excerpts' : `Show ${excerpts.length-3} more excerpts`,attrs:{type:'button'},on:{click:()=>{state.evidenceExpanded=!state.evidenceExpanded;renderEvidence();}}}));
}

function renderTopbar() {
  const chip = $('topbar-context');
  const t = currentThread();
  const latest = threadMessages().filter((m) => m.response).pop();
  if (state.view === 'chat' && latest && latest.response) {
    const nf = latest.response.numerator_filters || {};
    const ds = latest.response.denominator_scope || {};
    const parts = [];
    const research = (latest.response.active_filters || {}).research;
    if ((latest.response.active_filters || {}).library_scope) parts.push('Selected Evidence Library records');
    if ((latest.response.active_filters || {}).source_scope) parts.push(`Separate ${latest.response.active_filters.source_scope.evidence_frame} evidence frame`);
    if (research) parts.push(research.topic);
    for (const k of Object.keys(ds)) parts.push(humanize(ds[k]));
    for (const k of Object.keys(nf)) if (!ds[k]) parts.push(humanize(nf[k]));
    chip.hidden = false;
    chip.textContent = parts.length ? `Active context: ${parts.join(' · ')}` : 'Active context: whole dataset';
  } else if (state.view === 'chat' && t) {
    chip.hidden = false;
    chip.textContent = 'Active context: none yet';
  } else {
    chip.hidden = true;
  }
}

function render() {
  renderThreads();
  if (state.view === 'chat') { renderStream(); renderEvidence(); }
  renderTopbar();
  const send = document.querySelector('.send');
  if (send) send.disabled = state.pending;
}

/* ---------- modal ---------- */
let modalReturnFocus = null;
function closeModal() { $('modal').hidden = true; $('modal-body').textContent = ''; document.body.classList.remove('modal-open'); if(modalReturnFocus?.isConnected)modalReturnFocus.focus(); }
function openModal(title, sub) {
  modalReturnFocus = document.activeElement;
  $('modal-title').textContent = title;
  $('modal-sub').textContent = sub || '';
  $('modal').hidden = false;
  document.body.classList.add('modal-open');
  $('modal-close').focus();
  $('modal-body').textContent = '';
  return $('modal-body');
}

function kvRow(k, v, mono) {
  return el('div', { class: 'kv' }, [
    el('dt', { text: k }),
    el('dd', mono ? { class: 'mono', text: v } : { text: v }),
  ]);
}

function recordView(rec) {
  const wrap = el('div', { class: 'record' });
  if(rec.frame){
    wrap.append(el('h3',{text:'Research findings'}),el('p',{text:rec.review_text}));
    const attributes=el('dl');
    for(const [key,value] of Object.entries(rec.source_attributes || {}))if(value!==null && value!==undefined && value!=='')attributes.append(kvRow(humanize(key),String(value)));
    wrap.append(attributes);
    const details=el('details',{class:'record-technical'},[el('summary',{text:'Research Details'}),el('p',{text:'Derived classifications, not a customer quotation. Labels are provisional; unknown is not no. Original customer text is not redistributed.'}),el('p',{text:JSON.stringify(rec.source_attributes)})]);
    if(rec.source_verification){
      wrap.append(el('p',{text:'Source verification: '+(rec.source_verification.retrieval_mode==='direct_page_visible_comments'?'direct page and visible comments':'indexed post and visible comments')+' · independent human verification pending.'}));
      if(rec.source_verification.reconciliation_status==='requester_choice_not_confirmed_by_source_check')wrap.append(el('p',{class:'scope-banner',text:'Source check does not confirm the saved provider-choice classification. Independent adjudication pending; the original classification is retained.'}));
      details.append(el('p',{text:JSON.stringify(rec.source_verification)}));
    }
    for(const link of String(rec.source_reference || '').match(/https?:\/\/[^\s"\]<>]+/g) || []){
      try{const url=new URL(link);if(['http:','https:'].includes(url.protocol))wrap.append(el('a',{text:'Open source reference',attrs:{href:url.href,target:'_blank',rel:'noopener noreferrer'}}));}catch(_error){}
    }
    wrap.append(el('p',{class:'muted',text:'Separate source denominator. Classifications are provisional.'}),details);
    return wrap;
  }
  const tags = [].concat(rec.research_tags || []);
  const cats = [].concat(rec.service_categories || []);
  const statement = el('details', {class:'record-statement',attrs:{open:''}},[
    el('summary',{text:state.dataset?.public_release ? (rec.review_text ? 'Sanitized public customer statement' : 'Customer statement · text withheld') : 'Original customer statement (locally redacted)'}),
    el('p',{class:'record-quotes',text:rec.review_text ? redact(rec.review_text) : 'Text withheld — unresolved privacy exception.'}),
  ]);
  wrap.append(statement, el('h3',{text:'Research classifications'}));
  wrap.append(el('dl', {}, [
    kvRow('Source', sourceLabel(rec.source)),
    kvRow('Rating', rec.rating ? `${rec.rating} / 5` : '—'),
    kvRow('Review date', dateLabel(rec.review_date)),
    kvRow('Primary barrier', humanize(rec.primary_barrier)),
    kvRow('Service categories', cats.filter((c) => c && c !== 'unknown').map(humanize).join(', ') || '—'),
    kvRow('Classification status', `${humanize(rec.classification_status)} · ${humanize(rec.classification_uncertainty)} uncertainty`),
    kvRow('Human validated', rec.human_reviewed ? 'Yes' : 'No — provisional'),
    kvRow('Service subcategories', (rec.service_subcategories || []).map(humanize).join(', ') || 'Not recorded'),
  ]));
  const excerpt = rec.evidence_excerpt || (rec.evidence && rec.evidence[0] && rec.evidence[0].excerpt) || '';
  wrap.append(el('div', {}, [
    el('div', { class: 'sub', text: 'Evidence excerpt' }),
    el('p', { class: 'record-quotes', text: excerpt ? `“${redact(excerpt, 400)}”` : 'No evidence excerpt recorded.' }),
  ]));
  if (tags.length) {
    const tagRow = el('div', { class: 'tags' });
    for (const v of tags) tagRow.append(el('span', { class: 'tag', text: humanize(v) }));
    wrap.append(el('div', {}, [el('div', { class: 'sub', text: 'Research tags' }), tagRow]));
  }
  const supporting=el('details',{class:'record-supporting'},[el('summary',{text:'Supporting excerpts & hypothesis relationships'})]);
  if (rec.evidence) for (const item of rec.evidence) supporting.append(el('div', {class: 'evidence-block'}, [
    el('span', {class: 'sub', text: `Recorded excerpt · ${humanize(item.field)} · ${humanize(item.method)}`}),
    el('p', {text: item.excerpt}),
  ]));
  if (rec.hypotheses) for (const item of rec.hypotheses) supporting.append(el('p', {class: 'muted', text:
    `${humanize(item.hypothesis_id)} · ${item.relationship} classification (provisional)`}));
  wrap.append(supporting,el('details',{class:'record-technical'},[el('summary',{text:'Research Details'}),el('p',{text:`Classification method: ${humanize(rec.classification_method) || 'Not recorded'}`}),el('p',{class:'mono',text:`Review ID: ${rec.review_id}`}),el('p',{class:'mono',text:`Dataset version: ${rec.dataset_version || state.datasetVersion}`}),el('p',{text:'Classifications are provisional. Privacy screening is not independent human verification. Counts are review records, never unique customers.'})]));
  return wrap;
}

async function openRecord(id, explicitFrame) {
  const body = openModal('Evidence record', 'Customer statement · classifications · provenance');
  $('modal-sub').dataset.reviewId=id;
  body.append(el('div', { class: 'sk', style: 'height:180px' }));
  try {
    const frame=explicitFrame || (state.view==='evidence' ? librarySelection().evidence_frame : threadMessages().filter(m=>m.response?.source_provenance).at(-1)?.response?.source_provenance?.frame);
    const rec = frame ? await api(`/api/library/records/${encodeURIComponent(id)}?evidence_frame=${encodeURIComponent(frame)}`) : state.view === 'evidence' ? await api(`/api/library/records/${encodeURIComponent(id)}`) : await getReview(id);
    body.textContent = '';
    body.append(recordView(rec));
    state.highlightId = id;
    if (state.view === 'chat') renderEvidence();
  } catch (err) {
    body.textContent = '';
    body.append(
      el('p', { class: 'empty', text: err.message }),
      el('button', { class: 'btn-ghost', text: 'Retry', attrs: { type: 'button' }, on: { click: () => openRecord(id) } })
    );
  }
}

async function openMatching(ids) {
  const latest=threadMessages().filter(m=>m.response).at(-1)?.response;
  return openLibrary({review_ids: ids,...(latest?.source_provenance ? {evidence_frame:latest.source_provenance.frame} : {})}, 'Exact chatbot finding population');
}

async function legacyMatchingModal(ids) {
  const body = openModal('Matching reviews', `${int(ids.length)} review IDs returned by this answer`);
  const listBox = el('div', { class: 'record' });
  const footer = el('div', { class: 'followups' });
  body.append(
    el('p', { class: 'muted', text: 'Exactly the review IDs the backend counted for this answer — loaded lazily in small batches.' }),
    listBox, footer
  );
  let cursor = 0;
  const BATCH = 8;

  async function loadBatch() {
    btn.disabled = true;
    btn.textContent = 'Loading…';
    const slice = ids.slice(cursor, cursor + BATCH);
    const placeholders = slice.map(() => {
      const ph = el('div', { class: 'match-item' }, [el('div', { class: 'sk' })]);
      listBox.append(ph);
      return ph;
    });
    try {
      const results = await Promise.all(slice.map((id) => getReview(id)));
      results.forEach((rec, i) => {
        placeholders[i].textContent = '';
        const excerpt = rec.evidence_excerpt || (rec.evidence && rec.evidence[0] && rec.evidence[0].excerpt) || '';
        const head = el('div', { class: 'ev-meta' }, [
          el('button', {
            class: 'ev-id', text: rec.review_id, attrs: { type: 'button' },
            on: { click: () => openRecord(rec.review_id) },
          }),
          el('span', { class: 'ev-src', text: `${sourceLabel(rec.source)} · ${dateLabel(rec.review_date)}${rec.rating ? ` · ${rec.rating}★` : ''}` }),
        ]);
        const tags = el('div', { class: 'tags' });
        for (const v of [].concat(rec.research_tags || []).slice(0, 5)) tags.append(el('span', { class: 'tag', text: humanize(v) }));
        placeholders[i].append(head, el('p', { class: 'ev-excerpt', text: excerpt ? `“${redact(excerpt, 300)}”` : 'No evidence excerpt recorded.' }), tags);
      });
      cursor += BATCH;
    } catch (err) {
      placeholders.forEach((p) => p.remove());
      footer.textContent = '';
      footer.append(
        el('span', { class: 'muted', text: err.message }),
        el('button', { class: 'btn-ghost', text: 'Retry batch', attrs: { type: 'button' }, on: { click: () => { footer.textContent = ''; renderFooter(); loadBatch(); } } })
      );
      return;
    }
    footer.textContent = '';
    renderFooter();
  }
  const btn = el('button', { class: 'btn-ghost', text: 'Load more', attrs: { type: 'button' }, on: { click: loadBatch } });
  function renderFooter() {
    btn.disabled = false;
    btn.textContent = 'Load more';
    if (cursor < ids.length) {
      footer.append(btn, el('span', { class: 'muted', text: `Showing ${int(cursor)} of ${int(ids.length)}` }));
    } else {
      footer.append(el('span', { class: 'muted', text: `All ${int(ids.length)} matching reviews shown` }));
    }
  }
  renderFooter();
  await loadBatch();
}

/* ---------- wiring ---------- */
function init() {
  buildSuggested();
  // Keep the primary navigation stable when a first conversation is created.
  const resume=$('nav-chat');resume.className='link';resume.replaceChildren(document.createTextNode('Resume'));resume.title='Resume current conversation';
  document.querySelector('.threads-head').append(resume);$('btn-new-thread').hidden=true;
  document.querySelector('.stream-col').prepend($('topbar-context'));
  for(const item of document.querySelectorAll('.nav-item')){item.title=item.textContent.trim();item.setAttribute('aria-label',item.title);}
  $('btn-new-conversation').setAttribute('aria-label','New conversation');
  $('btn-reset').textContent='Reset';$('btn-reset').setAttribute('aria-label','Reset conversation');

  $('home-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const q = $('home-input').value;
    if (!q.trim()) { $('home-hint').textContent = 'Type a question first — every suggestion above also works.'; return; }
    $('home-input').value = '';
    ask(q);
  });

  $('home-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('home-form').requestSubmit(); }
  });

  $('chat-form').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('chat-input');
    const q = input.value;
    if (!q.trim() || state.pending) return;
    input.value = '';
    ask(q);
  });
  $('chat-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('chat-form').requestSubmit(); }
  });

  $('btn-new-conversation').addEventListener('click', startNewConversation);
  $('btn-new-thread').addEventListener('click', startNewConversation);
  $('nav-home').addEventListener('click', () => showView('home'));
  $('nav-chat').addEventListener('click', () => {
    if (!currentThread() && !state.threads.some((t) => t.messages.length)) showView('home');
    else showView('chat');
  });
  $('btn-reset').addEventListener('click', () => {
    state.librarySelection = null;
    const t = currentThread();
    if (t) { t.messages = []; t.title = 'New conversation'; state.threads = state.threads.filter((x) => x.messages.length); }
    state.highlightId = null;
    state.currentId = null;
    showView('home');
  });
  $('btn-view-all').addEventListener('click', () => {
    const latest = threadMessages().filter((m) => m.response).pop();
    if (latest) openMatching(latest.response.matching_review_ids || []);
  });
  $('rail-toggle').addEventListener('click', () => {
    if(innerWidth<768){const open=document.body.classList.toggle('rail-open');$('nav-scrim').hidden=!open;$('rail-toggle').setAttribute('aria-expanded',String(open));if(open)$('nav-home').focus();}
    else {document.body.classList.toggle('rail-collapsed');$('rail-toggle').setAttribute('aria-expanded',String(!document.body.classList.contains('rail-collapsed')));}
  });
  $('nav-scrim').addEventListener('click',()=>{document.body.classList.remove('rail-open');$('nav-scrim').hidden=true;$('rail-toggle').focus();});
  $('home-library').addEventListener('click',()=>openLibrary({}));
  $('home-insights').addEventListener('click',openInsights);
  $('evidence-toggle').addEventListener('click',()=>{state.evidenceOpen=!state.evidenceOpen;renderEvidence();});
  $('evidence-close').addEventListener('click',()=>{state.evidenceOpen=false;renderEvidence();$('evidence-toggle').focus();});
  $('modal-close').addEventListener('click', closeModal);
  $('modal').addEventListener('click', (e) => { if (e.target === $('modal')) closeModal(); });
  document.addEventListener('keydown', (e) => {
    if(e.key==='Escape'){if(!$('modal').hidden)closeModal();else if(document.body.classList.contains('rail-open')){$('nav-scrim').click();}else if(state.evidenceOpen){state.evidenceOpen=false;renderEvidence();$('evidence-toggle').focus();}}
    const trap=!$('modal').hidden ? $('modal') : document.body.classList.contains('rail-open') ? $('app-rail') : null;
    if(e.key==='Tab' && trap){const items=[...trap.querySelectorAll('button:not([disabled]),a[href],input,select,summary,[tabindex="0"]')].filter(n=>n.offsetParent!==null);const first=items[0],last=items.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus();}}
  });

  loadDataset();
  showView('home');
}

document.addEventListener('DOMContentLoaded', init);
