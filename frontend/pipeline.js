'use strict';
/* Read-only operational presentation. Never invokes a production write endpoint. */
function executionTime(value) {
  if(!value)return 'Not yet recorded';
  const date=new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}).format(date);
}
async function loadPipeline() {
  $('pipeline-error').textContent='';
  try {
    const data=await api('/api/pipeline');
    const collection=data.last_collection, classification=data.classification, validation=data.last_validation, publication=data.last_publication_attempt;
    const isolated=!!data.test_data, historical=data.environment==='public';
    $('pipeline-environment').textContent=isolated ? 'Isolated synthetic dataset' : historical ? 'Public snapshot · not private live status' : 'Private live status';
    const notice=$('view-pipeline').querySelector('.scope-banner');
    notice.textContent=historical ? 'Public research snapshot. Processing results reflect release time, not private live status.' : isolated ? 'Isolated synthetic test data — not research findings.' : 'Private processing status. Privacy exceptions remain withheld; public research is published separately.';
    const outstanding=data.outstanding_at_snapshot||{};
    const metrics=$('pipeline-metrics');metrics.replaceChildren();
    for(const [label,value,note]of [
      ['Classified records',int(data.classified_record_count),'Actual displayed dataset'],
      ['New reviews',int(data.new_review_count),'Latest recorded collection'],
      ['Duplicates',int(data.duplicate_count),'Excluded from the new batch'],
      ['Eligible pending',int(outstanding.eligible_records),'Fresh eligible work; exceptions excluded'],
      ['Validation exceptions',int(outstanding.validation_exceptions),'Not automatically retried'],
       ['Privacy exceptions',int(outstanding.privacy_exceptions),'Withheld from external processing'],
      ['Newly classified',int(classification?.newly_classified),'Latest processing action, not parent total'],
       ['Independent review pending',int(outstanding.human_semantic_qa_pending),'Structural checks do not establish semantic accuracy'],
    ])metrics.append(el('section',{class:'card'},[el('p',{class:'section-label',text:label}),el('p',{class:'pipeline-value',text:value}),el('p',{class:'muted',text:note})]));

    const stages=$('pipeline-stages');stages.replaceChildren();
    const privacyPending=outstanding.awaiting_screening>0;
    const items=[
      ['Collection','Bounded Google Play and Apple feed collection.',collection?.status || 'not_yet_executed',false],
      ['Deduplication','Normalize and compare canonical identities and text hashes.',collection?.status==='success' || collection?.status==='partial' ? 'success':'not_yet_executed',false],
      ['Privacy screening','Unresolved exceptions remain withheld. Screening is automated, not independent human verification.',privacyPending ? 'pending_screening':'automatically_screened',false],
      ['Classification results','Research tags and supporting evidence. Classifications remain provisional.',classification?.status || 'not_yet_executed',false],
      ['Validation','Schema, codebook, identity, literal excerpts and provenance; eligible subsets retain full validation.',data.validation_outcome||validation?.status||'not_yet_executed',false],
      ['Publication',historical?'This website serves a validated sanitized snapshot. Owner-triggered publication, not live private replication.':'Validated private publication; owner publishes a sanitized snapshot separately.',historical?'sanitized_snapshot_published':publication?.status || 'not_yet_executed',true],
    ];
    items.forEach(([name,description,status,manual],index)=>{
      const state=/fail|reject|error/.test(status)?'failed':/pending|paused|withheld|exception/.test(status)?'pending':/success|passed|published|validated|approved|completed|checked|screened/.test(status)?'success':'not_executed';
      stages.append(el('article',{class:'pipeline-stage',attrs:{'data-state':state}},[
        el('span',{class:'pipeline-number',text:state==='success'?'✓':String(index+1).padStart(2,'0')}),
        el('div',{},[el('h3',{text:name}),el('span',{class:`pipeline-status ${state==='pending'?'pipeline-pending':state==='failed'?'pipeline-failed':''}`,text:humanize(status)}),el('p',{text:description}),manual?el('span',{class:'manual-boundary',text:'◇ Owner-triggered public publication'}):null]),
      ]));
    });

    const history=$('pipeline-history');history.replaceChildren();
    const events=[
      collection && {kind:'Latest local collection'+(historical?' · captured at release':''),time:collection.timestamp,status:collection.status,detail:`${int(collection.counts?.received)} received · ${int(collection.counts?.new)} new · ${int(collection.counts?.duplicates)} duplicates`},
      classification && {kind:'Latest processing action',time:classification.timestamp,status:classification.status,detail:`${int(classification.newly_classified)} newly classified · ${int(classification.published_this_execution)} privately published`},
      publication && {kind:'Latest private publication · captured result',time:publication.timestamp,status:publication.status,detail:humanize(publication.outcome || publication.validation)},
      historical && {kind:'Sanitized public snapshot',time:data.public_snapshot_published_at,status:'published',detail:data.dataset_version},
    ].filter(Boolean).sort((a,b)=>(new Date(b.time).getTime()||0)-(new Date(a.time).getTime()||0));
    for(const event of events)history.append(el('article',{class:'run-row'},[el('div',{},[el('strong',{text:event.kind}),el('p',{text:event.detail}),el('p',{text:executionTime(event.time)})]),el('span',{class:'pill',text:humanize(event.status)})]));
    if(!events.length)history.append(el('p',{class:'empty',text:'No pipeline execution has been recorded for this dataset.'}));
    if(!classification)history.append(el('p',{class:'empty',text:'No classification results are recorded for this dataset.'}));
    const journal=$('pipeline-journal');journal.replaceChildren();
    for(const [label,value]of [
      ['Dataset version',data.dataset_version],['Status scope',historical?'Public snapshot, not live':'Private live'],['Metadata as of',executionTime(data.metadata_as_of||classification?.timestamp)],
      ['Schedule',data.schedule],['Next scheduled run',data.schedule_enabled ? executionTime(data.next_scheduled_run):'Disabled — owner approval required'],
      ['Public snapshot timestamp',executionTime(data.public_snapshot_published_at)],['Privacy policy',data.privacy_policy||'uc-local-deid-v3'],
      ['Model requests · current action',int(classification?.model_requests)],['Micro-batches · current action',int(classification?.microbatches)],
      ['Previously classified · before action',int(classification?.previously_classified)],['Awaiting classification · exceptions included',int(data.pending_classification_count)],
      ['Validation',data.validation_outcome],['Collection execution ID',collection?.run_id || 'Not recorded'],
      ['Publication execution ID',publication?.run_id || 'Not recorded'],['Publication error',publication?.error || 'None recorded'],
      ['Classification error',classification?.provider_error || classification?.error || 'None recorded'],
    ])journal.append(el('p',{text:`${label}: ${value}`}));
    for(const source of collection?.source_outcomes || [])journal.append(el('p',{text:`${sourceLabel(source.source)}: ${source.status}${source.received!==undefined?` · ${int(source.received)} received`:''}${source.error_type?` · ${source.error_type}`:''}`}));
    if(historical&&data.metadata_available===false)journal.append(el('p',{text:'Operational metadata was not captured for this release; do not infer live counts.'}));
    const demonstration=$('pipeline-demo-link');demonstration.replaceChildren();
    let url=null;
    if(data.evaluator_url && /^https:\/\//.test(data.evaluator_url))url=data.evaluator_url;
    else if(['127.0.0.1','localhost'].includes(location.hostname))url='http://127.0.0.1:8789/';
    if(url)demonstration.append(el('a',{class:'btn-ghost',text:'Classification evaluation ↗',attrs:{href:url,target:'_blank',rel:'noopener noreferrer'}}),el('p',{class:'muted',text:'Separate synthetic dataset; no production write access.'}));
    else demonstration.append(el('p',{class:'muted',text:'The isolated evaluator URL has not been configured. No public production controls are available.'}));
  }catch(error){$('pipeline-error').textContent=error.message;}
}
document.addEventListener('DOMContentLoaded',()=>{
  $('nav-pipeline').addEventListener('click',()=>{showView('pipeline');loadPipeline();});
  $('pipeline-refresh').addEventListener('click',loadPipeline);
  $('nav-evaluation').addEventListener('click',()=>{showView('evaluation');loadClassificationEvaluation();});
});

function evaluationLabel(value){return ({app_pricing:'App pricing sample',trustpilot:'Trustpilot sample',service_category:'Service category',primary_pricing_issue:'Primary pricing issue'})[value]||value;}
function evaluationTable(headers,rows){
  const table=el('table',{class:'comparison-table'}),head=el('thead'),body=el('tbody');
  head.append(el('tr',{},headers.map(text=>el('th',{text,attrs:{scope:'col'}}))));
  for(const row of rows)body.append(el('tr',{},row.map(text=>el('td',{text:String(text)}))));
  table.append(head,body);return el('div',{class:'table-scroll'},[table]);
}
async function loadClassificationEvaluation(){
  $('evaluation-error').textContent='';
  try{
    const data=await api('/api/classification-evaluation'),overall=data.overall_agreement,grounding=data.evidence_grounding;
    const pct=rate=>new Intl.NumberFormat(undefined,{style:'percent',maximumFractionDigits:1}).format(rate);
    const metrics=$('evaluation-metrics');metrics.replaceChildren();
    for(const [label,value,note]of [
      ['Evaluation sample',String(data.reference_records),'20 app pricing · 10 Trustpilot cases'],
      ['Classification agreement',pct(overall.agreement),`${overall.agreed}/${overall.compared} comparable field classifications`],
      ['Evidence grounding',pct(grounding.exact_match_rate),`${grounding.exact_matches}/${grounding.references} reference excerpts match exactly`],
      ['Classification discrepancies',String(data.discrepancy_count),`${data.cases_with_discrepancies} cases with comparable-field differences`],
    ])metrics.append(el('section',{class:'card'},[el('p',{class:'section-label',text:label}),el('p',{class:'pipeline-value',text:value}),el('p',{class:'muted',text:note})]));
    $('evaluation-overall-definition').textContent=overall.definition;
    const fields=$('evaluation-fields');fields.replaceChildren();
    for(const item of data.field_agreement)fields.append(el('article',{},[el('h3',{text:evaluationLabel(item.field)+' · comparable references'}),el('p',{text:`${item.agreed}/${item.compared} · ${pct(item.agreement)} classification agreement`})]));
    for(const item of data.frame_field_agreement)fields.append(el('article',{},[el('h3',{text:evaluationLabel(item.frame)+' · '+evaluationLabel(item.field)}),el('p',{text:`${item.agreed}/${item.compared} · ${pct(item.agreement)} classification agreement`})]));
    fields.append(el('article',{},[el('h3',{text:'Provider action & Trustpilot primary pricing'}),el('p',{text:'Not scored as exact agreement: original labels and reference classifications represent different tasks. Provider identity or mention does not establish actual use.'})]));
    $('evaluation-grounding').textContent=grounding.definition+' Original-classification evidence grounding is unavailable: the sealed results contain no excerpts.';
    $('evaluation-discrepancy-count').textContent=`${data.discrepancy_count} comparable-field differences across ${data.cases_with_discrepancies} cases. These are discrepancies against supplied references, not confirmed classifier errors.`;
    $('evaluation-discrepancies').replaceChildren(evaluationTable(['Evaluation sample','Field','Original classification','Reference classification','Count'],data.discrepancy_summary.map(x=>[evaluationLabel(x.frame),evaluationLabel(x.field),x.original,x.reference,x.count])));
    const improvements=$('evaluation-improvements');improvements.replaceChildren();
    for(const item of data.improvements)improvements.append(el('article',{},[el('h3',{text:item.area}),el('p',{text:item.action}),el('p',{class:'muted',text:item.basis})]));
    const matrices=$('evaluation-confusion');matrices.replaceChildren();
    for(const group of data.frame_field_agreement){
      const cells=data.confusion_matrix.filter(x=>x.frame===group.frame&&x.field===group.field),labels=[...new Set(cells.flatMap(x=>[x.reference,x.original]))].sort();
      matrices.append(el('h3',{text:evaluationLabel(group.frame)+' · '+evaluationLabel(group.field)}),evaluationTable(['Reference ↓ / Original →',...labels],labels.map(label=>[label,...labels.map(original=>cells.find(x=>x.reference===label&&x.original===original)?.count||0)])));
    }
    $('evaluation-classes').replaceChildren(el('h3',{text:'Per-class counts · comparable fields'}),evaluationTable(['Field','Class','Reference classifications','Original classifications','Agreed'],data.per_class_counts.map(x=>[evaluationLabel(x.field),x.class,x.reference_count,x.original_count,x.agreed])));
    const details=$('evaluation-methodology'),d=data.research_details;details.replaceChildren();
    for(const text of [
      `Reference-set methodology: ${d.reference_method}. Workbook annotation method: ${d.annotation_methods.join(', ')}. Original review status: ${d.review_statuses.join(', ')}. Reviewer recorded for ${d.reviewer_present_records}/30 cases. No manual confirmation or independent human approval was inferred.`,
      `${d.identity_reconciled_records}/30 references reconciled on golden ID, evidence ID, source, frame, source locator and exact review text. ${d.codebook_values_validated_records}/30 classification values validated against the annotation guide and category codebook crosswalk.`,
      `References frozen at ${d.reference_frozen_at}; sealed comparison started at ${d.comparison_started_at}. Freeze checksum: ${d.reference_freeze_sha256}. Historical blinding during workbook preparation is unverified.`,
      d.numerical_method,`Additional model requests: ${d.model_requests}.`,...data.limitations,
      'Category codebook crosswalk: '+Object.entries(d.category_crosswalk).map(([a,b])=>a+' → '+b).join('; '),
      'Supplementary diagnostic only: '+data.trustpilot_price_signal_diagnostic.definition+` Concordance ${data.trustpilot_price_signal_diagnostic.concordant}/${data.trustpilot_price_signal_diagnostic.compared}; excluded from classification agreement.`,
    ])details.append(el('p',{text}));
  }catch(error){$('evaluation-error').textContent='Classification evaluation unavailable: '+error.message;}
}
