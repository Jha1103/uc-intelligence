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
    notice.textContent=historical ? 'PUBLIC SNAPSHOT — classified records and aggregate pipeline results captured at sanitized release time. This is not live private status or cloud collection. Later local actions appear only after the owner publishes a new snapshot.' : isolated ? 'ISOLATED SYNTHETIC TEST DATA — not research findings.' : 'PRIVATE LIVE — uc-local-deid-v3 automatically screens inputs before AI. Eligible micro-batches are processed and validated successes published privately; unresolved exceptions remain private. Human semantic QA and public publication remain separate.';
    const outstanding=data.outstanding_at_snapshot||{};
    const metrics=$('pipeline-metrics');metrics.replaceChildren();
    for(const [label,value,note]of [
      ['Classified records',int(data.classified_record_count),'Actual displayed dataset'],
      ['New reviews',int(data.new_review_count),'Latest recorded collection'],
      ['Duplicates',int(data.duplicate_count),'Excluded from the new batch'],
      ['Eligible pending',int(outstanding.eligible_records),'Fresh eligible work; exceptions excluded'],
      ['Validation exceptions',int(outstanding.validation_exceptions),'Not automatically retried'],
      ['Privacy exceptions',int(outstanding.privacy_exceptions),'Withheld from external AI'],
      ['Newly classified',int(classification?.newly_classified),'Latest processing action, not parent total'],
      ['Human semantic QA pending',int(outstanding.human_semantic_qa_pending),'Schema validation is not human validation'],
    ])metrics.append(el('section',{class:'card'},[el('p',{class:'section-label',text:label}),el('p',{class:'pipeline-value',text:value}),el('p',{class:'muted',text:note})]));

    const stages=$('pipeline-stages');stages.replaceChildren();
    const privacyPending=outstanding.awaiting_screening>0;
    const items=[
      ['Collection','Bounded Google Play and Apple feed collection.',collection?.status || 'not_yet_executed',false],
      ['Deduplication','Normalize and compare canonical identities and text hashes.',collection?.status==='success' || collection?.status==='partial' ? 'success':'not_yet_executed',false],
      ['Privacy screening','uc-local-deid-v3 local screening; unresolved exceptions withheld. Not guaranteed anonymization or human approval.',privacyPending ? 'pending_screening':'automatically_screened',false],
      ['AI classification','Real model requests in resumable micro-batches. Labels remain provisional.',classification?.status || 'not_yet_executed',false],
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
      classification && {kind:'Latest processing action',time:classification.timestamp,status:classification.status,detail:`${int(classification.newly_classified)} newly classified · ${int(classification.model_requests)} requests · ${int(classification.published_this_execution)} privately published · not human validated`},
      publication && {kind:'Latest private publication · captured result',time:publication.timestamp,status:publication.status,detail:humanize(publication.outcome || publication.validation)},
      historical && {kind:'Sanitized public snapshot',time:data.public_snapshot_published_at,status:'published',detail:data.dataset_version},
    ].filter(Boolean).sort((a,b)=>(new Date(b.time).getTime()||0)-(new Date(a.time).getTime()||0));
    for(const event of events)history.append(el('article',{class:'run-row'},[el('div',{},[el('strong',{text:event.kind}),el('p',{text:event.detail}),el('p',{text:executionTime(event.time)})]),el('span',{class:'pill',text:humanize(event.status)})]));
    if(!events.length)history.append(el('p',{class:'empty',text:'No pipeline execution has been recorded for this dataset.'}));
    if(!classification)history.append(el('p',{class:'empty',text:'No AI classification run is recorded for this dataset.'}));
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
    if(url)demonstration.append(el('a',{class:'btn-ghost',text:'Run Discovery Engine demo ↗',attrs:{href:url,target:'_blank',rel:'noopener noreferrer'}}),el('p',{class:'muted',text:historical?'Separate synthetic dataset. Real n8n and AI; no production write access.':'Separate localhost evaluator service required. Synthetic inputs only; this link never starts production collection.'}));
    else demonstration.append(el('p',{class:'muted',text:'The isolated evaluator URL has not been configured. No public production controls are available.'}));
  }catch(error){$('pipeline-error').textContent=error.message;}
}
document.addEventListener('DOMContentLoaded',()=>{
  $('nav-pipeline').addEventListener('click',()=>{showView('pipeline');loadPipeline();});
  $('pipeline-refresh').addEventListener('click',loadPipeline);
});
