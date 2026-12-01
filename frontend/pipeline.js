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
    $('pipeline-environment').textContent=isolated ? 'Isolated synthetic dataset' : 'Production research';
    const notice=$('view-pipeline').querySelector('.scope-banner');
    notice.textContent=historical ? 'Hosted approved snapshot. Collection results are historical local executions, not live cloud scraping. The local collector needs the MacBook; the hosted application and isolated evaluator do not.' : isolated ? 'ISOLATED SYNTHETIC TEST DATA — these execution results are not research findings. Privacy approval, structural validation and human semantic QA remain distinct.' : 'Collection is automated. AI classification runs in micro-batches after explicit privacy approval. Human quality assurance and public-release approval remain separate.';
    const metrics=$('pipeline-metrics');metrics.replaceChildren();
    for(const [label,value,note]of [
      ['New reviews',int(data.new_review_count),'Latest recorded collection'],
      ['Duplicates',int(data.duplicate_count),'Excluded from the new batch'],
      ['Awaiting classification',int(data.pending_classification_count),'Privacy approval may be required'],
      ['Newly published',int(publication?.new_records),'Latest publication attempt'],
    ])metrics.append(el('section',{class:'card'},[el('p',{class:'section-label',text:label}),el('p',{class:'pipeline-value',text:value}),el('p',{class:'muted',text:note})]));

    const stages=$('pipeline-stages');stages.replaceChildren();
    const privacyPending=data.pending_batches?.some(b=>!b.privacy_review) || (!classification && data.pending_classification_count>0);
    const items=[
      ['Collection','Bounded Google Play and Apple feed collection.',collection?.status || 'not_yet_executed',false],
      ['Deduplication','Normalize and compare canonical identities and text hashes.',collection?.status==='success' || collection?.status==='partial' ? 'success':'not_yet_executed',false],
      ['Privacy screening','Only explicitly approved inputs can reach external AI.',privacyPending ? 'pending_privacy_approval':classification ? 'approved_inputs_only':'not_yet_executed',true],
      ['AI classification','Real model requests in resumable micro-batches. Labels remain provisional.',classification?.status || 'not_yet_executed',false],
      ['Validation','Schema, codebook, identity, exact excerpts and complete coverage.',classification?.status==='schema_validated' || classification?.status==='published' ? 'success':validation?.status || publication?.validation || 'not_yet_executed',false],
      ['Publication','Atomic private snapshot. Public excerpts require separate approval.',publication?.status || 'not_yet_executed',true],
    ];
    items.forEach(([name,description,status,manual],index)=>{
      const state=/fail|reject|error/.test(status)?'failed':/pending|paused|withheld/.test(status)?'pending':/success|passed|published|validated|approved/.test(status)?'success':'not_executed';
      stages.append(el('article',{class:'pipeline-stage',attrs:{'data-state':state}},[
        el('span',{class:'pipeline-number',text:state==='success'?'✓':String(index+1).padStart(2,'0')}),
        el('div',{},[el('h3',{text:name}),el('span',{class:`pipeline-status ${state==='pending'?'pipeline-pending':state==='failed'?'pipeline-failed':''}`,text:humanize(status)}),el('p',{text:description}),manual?el('span',{class:'manual-boundary',text:index===2?'◇ Manual input approval':'◇ Public-release approval'}):null]),
      ]));
    });

    const history=$('pipeline-history');history.replaceChildren();
    const events=[
      collection && {kind:historical?'Historical local collection':'Review collection',time:collection.timestamp,status:collection.status,detail:`${int(collection.counts?.received)} received · ${int(collection.counts?.new)} new · ${int(collection.counts?.duplicates)} duplicates`},
      classification && {kind:'Batched AI classification',time:classification.timestamp,status:classification.status,detail:`${int(classification.ai_classified)} classified · ${int(classification.failed_classifications)} failed · not human validated`},
      publication && {kind:historical?'Approved public release':'Private dataset publication',time:publication.timestamp || data.last_successful_publication,status:publication.status,detail:humanize(publication.outcome || publication.validation)},
    ].filter(Boolean).sort((a,b)=>(new Date(b.time).getTime()||0)-(new Date(a.time).getTime()||0));
    for(const event of events)history.append(el('article',{class:'run-row'},[el('div',{},[el('strong',{text:event.kind}),el('p',{text:event.detail}),el('p',{text:executionTime(event.time)})]),el('span',{class:'pill',text:humanize(event.status)})]));
    if(!events.length)history.append(el('p',{class:'empty',text:'No pipeline execution has been recorded for this dataset.'}));
    if(!classification)history.append(el('p',{class:'empty',text:'No AI classification run is recorded for this dataset.'}));
    const journal=$('pipeline-journal');journal.replaceChildren();
    for(const [label,value]of [
      ['Dataset version',data.dataset_version],['Last run',executionTime(data.last_execution?.timestamp)],
      ['Schedule',data.schedule],['Next scheduled run',data.schedule_enabled ? executionTime(data.next_scheduled_run):'Disabled — owner approval required'],
      ['Latest approved publication',executionTime(data.last_successful_publication)],['AI model',classification?.model || 'No model request recorded'],
      ['Model requests · last run',int(classification?.model_requests)],['Model requests · batch total',int(classification?.model_requests_total)],
      ['Validation',data.validation_outcome],['Collection execution ID',collection?.run_id || 'Not recorded'],
      ['Publication execution ID',publication?.run_id || 'Not recorded'],['Publication error',publication?.error || 'None recorded'],
      ['Classification error',classification?.provider_error || classification?.error || 'None recorded'],
    ])journal.append(el('p',{text:`${label}: ${value}`}));
    for(const source of collection?.source_outcomes || [])journal.append(el('p',{text:`${sourceLabel(source.source)}: ${source.status}${source.received!==undefined?` · ${int(source.received)} received`:''}${source.error_type?` · ${source.error_type}`:''}`}));
    for(const batch of data.pending_batches || [])journal.append(el('p',{class:'mono',text:`${batch.batch_id} · ${int(batch.records)} pending · privacy ${batch.privacy_review?'attested':'review required'}`}));
    if(historical)journal.append(el('p',{text:'Historical Google Play collection: 50 received, 41 new, 9 duplicates. Apple returned zero; populated Apple extraction was not demonstrated.'}));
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
