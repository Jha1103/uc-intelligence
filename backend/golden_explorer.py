"""Strict read-only public projection; never loads private annotations or mappings."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re

FORMAT = 'uc-golden-explorer-v1'
CASE_FIELDS = {'golden_id','source','frame','service_category','original','reference','comparisons',
               'review_text','supporting_evidence','reference_reasoning','privacy','has_disagreement'}
LABEL_FIELDS = {'service_category','primary_pricing_issue','provider_action','alternative_mention'}
TEXT_FIELDS = ('review_text','supporting_evidence','reference_reasoning')
CATEGORIES = {'Unknown','AC','Appliance repair','Cleaning','Salon','Massage','Plumbing','Electrical','Carpentry','Painting','Pest control','InstaHelp','Native','Multiple categories','Other'}
PRICING = {'Changed after booking','Fees and surge','Too high','Scope or package','Other','Unclear','No pricing evidence'}
PROVIDERS = {'Actual alternative used','Alternative intended','Alternative recommended','Comparison only','UC used','Unknown'}


def validate(data):
    if set(data) != {'format','policy','methodology','cases','reconciliation'} or data['format'] != FORMAT:
        raise ValueError('invalid_golden_projection')
    if data['policy'] != 'uc-local-deid-v3_existing_release_derived_supplement_v1':
        raise ValueError('invalid_golden_policy')
    if data['methodology'] != 'AI-assisted supplied references; no independent human validation; discrepancies are not adjudicated errors.':
        raise ValueError('invalid_golden_methodology')
    cases=data['cases']
    if len(cases)!=30 or {c['golden_id'] for c in cases}!={f'G-P{i:02}' for i in range(1,21)}|{f'G-T{i:02}' for i in range(1,11)}:
        raise ValueError('golden_identity_coverage')
    counts={'compared':0,'agreed':0,'discrepancies':0,'affected_cases':0}
    for c in cases:
        if set(c)!=CASE_FIELDS or c['frame'] not in ('app_pricing','trustpilot') or c['source'] not in ('google_play','trustpilot'):
            raise ValueError('invalid_golden_case')
        if set(c['original'])!=LABEL_FIELDS or set(c['reference'])!=LABEL_FIELDS or set(c['privacy'])!=set(TEXT_FIELDS):
            raise ValueError('invalid_golden_labels')
        original_allowed={'service_category':CATEGORIES|{'Not said'},'primary_pricing_issue':PRICING|{'Yes','No','Not said','Unknown'},'provider_action':{None,'Local person','Not said','Other app','Urban Company'},'alternative_mention':{None,'Yes','No','Not said'}}
        reference_allowed={'service_category':CATEGORIES,'primary_pricing_issue':PRICING,'provider_action':PROVIDERS,'alternative_mention':{None}}
        if any(c['original'][k] not in original_allowed[k] or c['reference'][k] not in reference_allowed[k] for k in LABEL_FIELDS):
            raise ValueError('unrecognized_golden_label')
        if c['service_category']!=c['reference']['service_category']:
            raise ValueError('golden_category_mismatch')
        if c['frame']=='trustpilot' and any(c[k] for k in TEXT_FIELDS):
            raise ValueError('supplement_customer_text_forbidden')
        if len(c['comparisons'])!=3 or {x['field'] for x in c['comparisons']}!={'service_category','primary_pricing_issue','provider_action'}:
            raise ValueError('invalid_golden_comparison_fields')
        for field in TEXT_FIELDS:
            r=c['privacy'][field]
            if set(r)!={'status','policy','text_sha256'} or r['policy']!='uc-local-deid-v3' or r['status'] not in ('released','withheld'):
                raise ValueError('invalid_golden_privacy_receipt')
            if r['text_sha256']!=hashlib.sha256(c[field].encode()).hexdigest() or (r['status']=='withheld' and c[field]):
                raise ValueError('invalid_golden_text_hash')
        different=False
        for comp in c['comparisons']:
            if set(comp)!={'field','original','reference','status','reason'}:
                raise ValueError('invalid_golden_comparison')
            comparable=comp['field']=='service_category' or (comp['field']=='primary_pricing_issue' and c['frame']=='app_pricing')
            status=('agreed' if comp['original']==comp['reference'] else 'disagreed') if comparable else 'non_comparable'
            if comp['status']!=status:raise ValueError('golden_comparison_status_mismatch')
            original=c['original'][comp['field']]
            if comp['field']=='service_category' and original=='Not said':original='Unknown'
            if comp['original']!=original or comp['reference']!=c['reference'][comp['field']]:
                raise ValueError('golden_comparison_label_mismatch')
            if comparable:
                counts['compared']+=1;counts['agreed']+=int(status=='agreed');counts['discrepancies']+=int(status=='disagreed')
                different=different or status=='disagreed'
        if c['has_disagreement'] is not different:raise ValueError('golden_case_status_mismatch')
        counts['affected_cases']+=int(different)
    if counts!={'compared':50,'agreed':35,'discrepancies':15,'affected_cases':14} or data['reconciliation']!=counts:
        raise ValueError('golden_aggregate_mismatch')
    raw=json.dumps(data,ensure_ascii=False)
    if re.search(r'AIza[\w-]{30,}|gh[pousr]_[\w]{30,}|/Users/|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|https?://|\.private\.',raw):
        raise ValueError('private_golden_value')
    return data


def load(path=None):
    root=Path(__file__).resolve().parents[1]
    default=root/'resources/golden_set.json'
    if not default.exists() and os.environ.get('UC_PUBLIC_MODE')!='1':
        default=root/'dist/github/uc-intelligence/resources/golden_set.json'
    return validate(json.loads(Path(path or os.environ.get('UC_GOLDEN_SET',default)).read_text()))


def csv_export(data):
    validate(data);out=io.StringIO(newline='');fields=['golden_id','source','service_category',*TEXT_FIELDS,'original_json','reference_json','comparisons_json','privacy_json']
    w=csv.DictWriter(out,fieldnames=fields);w.writeheader()
    for c in data['cases']:
        r={k:c[k] for k in fields if k in c}
        for k in ('original','reference','comparisons','privacy'):r[k+'_json']=json.dumps(c[k],ensure_ascii=False)
        w.writerow({k: "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for k,v in r.items()})
    return '\ufeff'+out.getvalue()
