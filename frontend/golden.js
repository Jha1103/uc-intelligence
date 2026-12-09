'use strict';
let goldenData=null;
function goldenCase(c){
  const details=el('details',{class:'card golden-case',attrs:{'data-golden-id':c.golden_id}});
  details.append(el('summary',{text:`${c.golden_id} · ${sourceLabel(c.source)} · ${c.service_category} · ${c.has_disagreement?'Disagreement':'Comparable fields agree'}`}));
  details.append(el('h3',{text:'Privacy-screened review'}),el('p',{class:'golden-text',text:c.review_text||'Text withheld under the release policy.'}));
  details.append(evaluationTable(['Field','Original classification','Reference classification','Comparison'],c.comparisons.map(x=>[evaluationLabel(x.field),x.original||'Not supplied',x.reference||'Not supplied',humanize(x.status)])));
  details.append(el('p',{class:'muted',text:'Original supplied labels (before comparison normalization): '+JSON.stringify(c.original)}));
  details.append(el('h3',{text:'Supporting evidence'}),el('p',{class:'golden-text',text:c.supporting_evidence||'Reference excerpt withheld. Original-prediction excerpts were not supplied.'}));
  details.append(el('h3',{text:'Reference reasoning'}),el('p',{class:'golden-text',text:c.reference_reasoning||'Reasoning withheld under the release policy.'}));
  for(const x of c.comparisons.filter(x=>x.status==='non_comparable'))details.append(el('p',{class:'muted',text:evaluationLabel(x.field)+': '+x.reason}));
  return details;
}
function renderGoldenCases(){
  if(!goldenData)return;
  const search=$('golden-search').value.trim().toLowerCase(),source=$('golden-source').value,category=$('golden-category').value,only=$('golden-only-disagreements').checked;
  const cases=goldenData.cases.filter(c=>(!source||c.source===source)&&(!category||c.service_category===category)&&(!only||c.has_disagreement)&&(!search||JSON.stringify(c).toLowerCase().includes(search)));
  $('golden-count').textContent=`${cases.length} of 30 cases`;
  $('golden-cases').replaceChildren(...cases.map(goldenCase));
  if(!cases.length)$('golden-cases').append(el('p',{text:'No cases match these filters.'}));
  $('golden-discrepancy-cases').replaceChildren(...goldenData.cases.filter(c=>c.has_disagreement).map(goldenCase));
}
async function loadGoldenCases(){
  $('golden-error').textContent='';
  try{
    if(!goldenData){
      goldenData=await api('/api/golden-set');
      for(const source of [...new Set(goldenData.cases.map(c=>c.source))].sort())$('golden-source').append(el('option',{text:sourceLabel(source),attrs:{value:source}}));
      for(const category of [...new Set(goldenData.cases.map(c=>c.service_category))].sort())$('golden-category').append(el('option',{text:category,attrs:{value:category}}));
    }
    renderGoldenCases();
  }catch(error){$('golden-error').textContent='Golden Set unavailable: '+error.message;$('golden-discrepancy-cases').textContent='Case-level comparisons could not be loaded.';}
}
function selectEvaluationTab(name){
  for(const button of document.querySelectorAll('[data-evaluation-tab]'))button.setAttribute('aria-selected',String(button.dataset.evaluationTab===name));
  $('evaluation-overview').hidden=name!=='overview';$('evaluation-golden').hidden=name!=='golden';$('evaluation-discrepancy-panel').hidden=name!=='discrepancies';
  if(name!=='overview')loadGoldenCases();
}
document.addEventListener('DOMContentLoaded',()=>{
  for(const b of document.querySelectorAll('[data-evaluation-tab]'))b.addEventListener('click',()=>{selectEvaluationTab(b.dataset.evaluationTab);history.replaceState(null,'','#evaluation/'+b.dataset.evaluationTab);});
  for(const id of ['golden-search','golden-source','golden-category','golden-only-disagreements'])$(id).addEventListener(id==='golden-search'?'input':'change',renderGoldenCases);
  const route=()=>{if(location.hash.startsWith('#evaluation/')){showView('evaluation');loadClassificationEvaluation();selectEvaluationTab(location.hash.split('/')[1]||'overview');}};
  window.addEventListener('hashchange',route);route();
});
