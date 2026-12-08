'use strict';
const button=document.getElementById('run'),statusNode=document.getElementById('status');
// Model and workflow output is always untrusted; never rendered as HTML.
function node(tag,text,cls){const element=document.createElement(tag);if(text!==undefined)element.textContent=String(text);if(cls)element.className=cls;return element;}
function renderResult(result){
  document.getElementById('execution-state').textContent=result.status==='success'?'Execution completed':result.status==='running'?'Still running':`Execution ${result.status || 'failed'}`;
  const summary=document.getElementById('result-summary');summary.replaceChildren();
  const count=result.collection_counts || {};
  for(const [label,value]of [['New inputs',count.new],['Duplicates',count.duplicates],['Snapshot records',result.total_review_records]]){
    const metric=node('div');metric.append(node('span',label),node('strong',typeof value==='number'?value.toLocaleString():'—'));summary.append(metric);
  }
  const evidence=document.getElementById('result-evidence');evidence.replaceChildren();
  if(result.status==='success'){
    evidence.append(node('p',`Validation ${result.validation}. ${result.new_records} newly classified test records published and retrieved. No human semantic validation is implied.`));
    for(const [index,record]of (result.retrieved_new_evidence || []).entries()){
      const quote=node('blockquote');quote.append(node('span',`Test evidence ${index+1} · ${record.source==='google_play'?'Google Play':'Apple App Store'}`),node('p',record.text));evidence.append(quote);
    }
    const methodology=node('details');methodology.append(node('summary','Methodology'),node('p',`Model: ${result.model} · Provider: ${result.provider}. Repeated import ${result.reimport_idempotent?'verified safe':'not verified'}.`,'muted'));evidence.append(methodology);
  }else evidence.append(node('p',result.status==='running'?'Execution is still in progress. No completed-stage claims are available.':'No completed snapshot is claimed. Inspect the recorded failure or paused state below; no preclassified output has been substituted.'));
  document.getElementById('output').textContent=JSON.stringify(result,null,2);
  document.getElementById('result').hidden=false;
}
button.addEventListener('click',async()=>{
  button.disabled=true;document.getElementById('result').hidden=true;
  statusNode.textContent='Requesting a controlled execution…';
  try{
    const response=await fetch('/demo/runs',{method:'POST',headers:{'Content-Type':'application/json','X-Demo-Intent':'execute'},body:'{}'});
    const job=await response.json();if(!response.ok)throw new Error(job.detail||'Execution request rejected.');
    statusNode.textContent='Processing synthetic inputs. Waiting for classification and validation results.';
    const started=Date.now();let result;
    do{
      await new Promise(resolve=>setTimeout(resolve,2000));
      const reply=await fetch('/demo/runs/'+encodeURIComponent(job.run_id));result=await reply.json();
      if(!reply.ok)throw new Error('Result unavailable.');
    }while(result.status==='running'&&Date.now()-started<250000);
    statusNode.textContent=result.status==='success'?'Actual workflow execution completed.':result.status==='running'?'Execution is still running; no completed result is claimed.':'Execution paused or failed. No successful classification is claimed.';
    renderResult(result);
  }catch(error){statusNode.textContent=error.message;}
  finally{button.disabled=false;button.replaceChildren(document.createTextNode('Run again in a fresh isolated session →'));}
});
