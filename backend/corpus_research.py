"""Validated multi-frame research planning and SQL execution.

No model-written SQL, no pooled source rates, no source relabelling. Open-ended
plans use only catalogued fields and bounded operators; metadata and common
analytical intents need no model. Public model input is closed-vocabulary only.
"""
import contextlib
import json
import re

from . import queries, source_research as sources
from .research_catalog import catalog, NAMES, evaluation

APP_FRAMES = {'app_reviews', 'google_play', 'apple_app_store'}
EXTRAS = {'benchmark': ('title','observed','satisfaction_evidence','applicability'),
          'ir_metrics': ('value','metric_definition'), 'ir_cohorts': ('value','metric_definition'),
          'ir_categories': ('value','metric_definition'), 'ir_documents': ('document_name',)}
ALIASES = [('trustpilot', r'\btrust\s*pilot\b'), ('reddit', r'\breddit\b'),
           ('google_play', r'google\s*play|play\s*store'), ('apple_app_store', r'apple|app\s*store'),
           ('app_reviews', r'app reviews|app-store reviews|app review'), ('benchmark', r'competitor|benchmark|growth experiments'),
           ('pricing', r'pricing annotations'), ('ir_categories', r'cross.category|category adoption'),
           ('ir_cohorts', r'investor.*cohort|cohort.*investor'), ('ir_documents', r'investor documents'),
           ('ir_metrics', r'investor|disclosures|earnings')]


def explicit_frames(question):
    frames = [frame for frame, pattern in ALIASES if re.search(pattern, question, re.I)]
    if 'ir_categories' in frames or 'ir_cohorts' in frames or 'ir_documents' in frames:
        frames = [f for f in frames if f != 'ir_metrics']
    if 'google_play' in frames or 'apple_app_store' in frames:
        frames = [f for f in frames if f != 'app_reviews']
    return frames


def referenced_ids(question):
    """Resolve literal IDs with bound SQL, never reinterpret source statements."""
    tokens=[t for t in re.findall(r'[A-Za-z0-9_-]{3,100}',question) if re.search(r'[0-9_]',t)]
    if not tokens:return {}
    found={}
    with contextlib.closing(queries._connect()) as c:
        ids=[r[0] for r in c.execute('SELECT review_id FROM reviews WHERE review_id IN (SELECT value FROM json_each(?))',(json.dumps(tokens),))]
        if ids:found['app_reviews']=ids
    if sources.available():
        with contextlib.closing(queries._connect(sources.database())) as c:
            for frame in sources.filter_values():
                table,identity,_,_=sources.relation(frame,c)
                ids=[r[0]for r in c.execute(f'SELECT "{identity}" FROM {table} WHERE "{identity}" IN (SELECT value FROM json_each(?))',(json.dumps(tokens),))]
                if ids:found[frame]=ids
    return found


def schema(frame, connection):
    table, identity, allowed, date = sources.relation(frame, connection)
    columns = {r[1] for r in connection.execute(f'PRAGMA table_info({sources.FRAMES[frame][0]})')}
    allowed = (*allowed, *(f for f in EXTRAS.get(frame, ()) if f in columns))
    return table, identity, allowed, date


def compile_filters(filters, allowed):
    if not isinstance(filters, dict) or set(filters)-set(allowed) or len(filters)>12:
        raise queries.InvalidFilterError('Unsupported analytical fields')
    clauses, params = [], []
    for field, condition in filters.items():
        values = condition if isinstance(condition, list) else [condition]
        if not 1 <= len(values) <= 12:
            raise queries.InvalidFilterError('Too many alternatives')
        alternatives = []
        for value in values:
            if isinstance(value, dict):
                if set(value) != {'contains'} or not isinstance(value['contains'], str) or len(value['contains'])>100:
                    raise queries.InvalidFilterError('Invalid text predicate')
                alternatives.append(f'instr(lower(COALESCE("{field}",\'\')),lower(?))>0');params.append(value['contains'])
            elif value is None or isinstance(value, (str,int,float)):
                alternatives.append(f'"{field}" IS ?');params.append(value)
            else:
                raise queries.InvalidFilterError('Invalid predicate')
        clauses.append('('+' OR '.join(alternatives)+')')
    return ' AND '.join(clauses) or '1', params


def execute(operation, db_path=None):
    if not isinstance(operation, dict) or set(operation)-{'frame','op','filters','group_by','terms','tags','base_ids','label'}:
        raise queries.InvalidFilterError('Invalid research operation')
    frame = operation.get('frame'); op = operation.get('op','records')
    if op not in ('records','group','count'):
        raise queries.InvalidFilterError('Unsupported analytical operation')
    filters = operation.get('filters') or {}; group = operation.get('group_by')
    if frame in APP_FRAMES:
        filters = {**filters, **({'source':frame} if frame != 'app_reviews' else {})}
        facts = queries.research_population(filters=filters, terms=operation.get('terms'), tags=operation.get('tags'),
            group_by=group, base_ids=operation.get('base_ids'), db_path=db_path)
        from .explorer import display_review
        records = []
        for rid in facts['matching_review_ids'][:6]:
            rec = display_review(rid, db_path);rec.update(frame=frame, excerpt=rec.get('evidence_excerpt') or rec.get('review_text','')[:300])
            records.append(rec)
        if group:
            spec=queries.GROUPABLE[group]
            expression,join=(f'reviews.{spec[1]}','') if spec[0]=='column' else (f'g.{spec[2]}',f' JOIN {spec[1]} g ON g.review_id=reviews.review_id')
            with contextlib.closing(queries._connect(db_path)) as c:
                for row in facts['distribution_rates']:
                    sql=f'SELECT DISTINCT reviews.review_id FROM reviews{join} WHERE reviews.review_id IN (SELECT value FROM json_each(?)) AND {expression} IS ? ORDER BY 1'
                    row['evidence_ids']=[r[0]for r in c.execute(sql,(json.dumps(facts['matching_review_ids']),row['value']))]
        facts.update(frame=frame, evidence_ids=facts['matching_review_ids'], rows=facts['distribution_rates'], records=records,
            selection={'filters':filters,'review_ids':facts['matching_review_ids']},
            definition='Existing app-review labels and/or released statement matches; overlapping coded signals, not customer prevalence.',
            sql_provenance={**facts['sql_provenance'],'engine':'backend.queries.research_population','criteria':facts['criteria'],'group_by':group})
        return facts
    if frame not in sources.FRAMES or not sources.available():
        raise queries.InvalidFilterError('Supplementary evidence unavailable')
    with contextlib.closing(queries._connect(sources.database())) as c:
        table, identity, allowed, _ = schema(frame, c)
        where, params = compile_filters(filters, allowed)
        scope = '1'; scope_params = []
        if operation.get('base_ids') is not None:
            base = operation['base_ids']
            if not isinstance(base,list) or len(base)>10000 or any(not isinstance(i,str) for i in base):
                raise queries.InvalidFilterError('Invalid source IDs')
            scope=f'"{identity}" IN (SELECT value FROM json_each(?))';scope_params=[json.dumps(base)]
        terms = operation.get('terms') or []
        if not isinstance(terms,list) or len(terms)>8 or any(not isinstance(t,str) or len(t)>100 for t in terms):
            raise queries.InvalidFilterError('Invalid source search')
        if terms:
            alternatives = []
            for term in terms:
                for field in allowed:
                    alternatives.append(f'instr(lower(COALESCE("{field}",\'\')),lower(?))>0');params.append(term)
            where += ' AND ('+' OR '.join(alternatives)+')'
        sql=f'SELECT "{identity}" FROM {table} WHERE ({scope}) AND ({where}) ORDER BY "{identity}"'
        ids=[r[0] for r in c.execute(sql,scope_params+params)]
        n,d,pct=c.execute(f'SELECT COUNT(DISTINCT CASE WHEN ({where}) THEN "{identity}" END),COUNT(DISTINCT "{identity}"),ROUND(100.0*COUNT(DISTINCT CASE WHEN ({where}) THEN "{identity}" END)/NULLIF(COUNT(DISTINCT "{identity}"),0),2) FROM {table} WHERE {scope}',params+params+scope_params).fetchone()
        rows=[];group_sql=None
        if group:
            if group not in allowed:raise queries.InvalidFilterError('Invalid grouping')
            group_sql=f'SELECT "{group}",COUNT(DISTINCT "{identity}"),ROUND(100.0*COUNT(DISTINCT "{identity}")/NULLIF(?,0),2),json_group_array(DISTINCT "{identity}") FROM {table} WHERE ({scope}) AND ({where}) GROUP BY "{group}" ORDER BY 2 DESC,1'
            rows=[{'value':r[0], 'count':r[1], 'denominator':n,'percentage':r[2], 'evidence_ids':json.loads(r[3]),
                   'is_missing_classification':r[0] in (None,'unknown','Unknown','Not said','')} for r in c.execute(group_sql,[n,*scope_params,*params])]
        return {'frame':frame,'numerator':n,'denominator':d,'percentage':pct,'evidence_ids':ids,'matching_review_ids':ids,
            'rows':rows,'group_by':group,'records':sources.records(frame,ids[:6]), 'status':'observed' if n else 'zero',
            'selection':{'evidence_frame':frame,'filters':{},'review_ids':ids},
            'sql_provenance':{'numerator_ids_sql':sql,'numerator_ids_parameters':scope_params+params,
                'denominator_sql':f'SELECT COUNT(DISTINCT "{identity}") FROM {table} WHERE {scope}','denominator_parameters':scope_params,
                'group_sql':group_sql,'group_parameters':[n,*scope_params,*params] if group_sql else []},
            'definition':'Supplied source attributes and provisional supplementary tags. Unknown and unclassified remain distinct; this frame is not pooled with other sources.'}


DEFAULT_GROUP = {'app_reviews':'primary_barrier','google_play':'primary_barrier','apple_app_store':'primary_barrier',
    'trustpilot':'semantic_unexpected_charges','reddit':'semantic_actual_choice','benchmark':'evidence_class',
    'pricing':'pricing_label_original','ir_metrics':'theme','ir_cohorts':'reporting_period','ir_categories':'unit','ir_documents':'document_type'}


def customer_library(selection, limit=20, offset=0):
    from .explorer import display_review
    if selection.get('filters') or selection.get('query') or set(selection)-{'evidence_frame','filters','query','review_ids'}:
        raise queries.InvalidFilterError('Choose a platform to apply source-specific filters')
    with contextlib.closing(queries._connect()) as c:
        app_ids=[r[0] for r in c.execute('SELECT review_id FROM reviews ORDER BY review_id')]
    tp_ids=sources.count('trustpilot')['evidence_ids'] if sources.available() else []
    ids=app_ids+tp_ids
    if selection.get('review_ids') is not None:
        if not isinstance(selection['review_ids'],list):raise queries.InvalidFilterError('Invalid IDs')
        allowed=set(selection['review_ids']);ids=[i for i in ids if i in allowed]
    with contextlib.closing(sqlite_connection()) as c:
        n=c.execute('SELECT COUNT(DISTINCT value) FROM json_each(?)',(json.dumps(ids),)).fetchone()[0]
    records=[]
    for rid in ids[offset:offset+limit]:
        if rid in tp_ids:records.extend(sources.records('trustpilot',[rid]))
        else:
            rec=display_review(rid);rec['evidence_frame']='app_reviews';records.append(rec)
    return {'count':n,'review_ids':ids,'selection':selection,'records':records,'has_more':offset+limit<n,
            'provenance':{'frame':'customer_reviews','definition':'App reviews plus Trustpilot only; linked pricing annotations excluded.'}}


def sqlite_connection():
    import sqlite3
    return sqlite3.connect(':memory:')


def insights(frame, filters=None):
    if frame in APP_FRAMES:
        fields=['primary_barrier','service_category','research_tag']
    else:
        fields={'trustpilot':['semantic_unexpected_charges','semantic_scope_clarity','semantic_category_trust','category_provisional'],
                'reddit':['semantic_consideration','semantic_recommendation','semantic_intention','semantic_actual_choice'],
                'benchmark':['evidence_class','verification_status'], 'pricing':['pricing_label_original','category_provisional'],
                'ir_metrics':['theme','unit','reporting_period'],'ir_cohorts':['reporting_period','unit'],
                'ir_categories':['unit','scope','year_basis'],'ir_documents':['document_type','reporting_period']}[frame]
    groups=[{**execute({'frame':frame,'op':'group','filters':filters or {},'group_by':f}), 'field':f} for f in fields]
    return {'frame':frame,'display_name':NAMES[frame],'groups':groups,'population':execute({'frame':frame,'filters':filters or {}}),
            'evaluation':evaluation(), 'limitations':'Separate source denominators. Overlapping themes are not population prevalence or measured retention effects.'}


def plan(question, frames, inherited=None):
    """Compile concepts into the same public structured query contract, not SQL.

    Group fields and categorical values are matched against the actual catalog;
    free topical queries search only allowlisted derived evidence fields. A model
    may refine unfamiliar terminology with the exact same validated contract.
    """
    q=question.lower(); operations=[]
    pricing=bool(re.search(r'pric|charg|fee|cost',q)); trust=bool(re.search(r'trust|reliab|quality',q))
    local=bool(re.search(r'local|technician|provider|choos',q))
    for frame in frames:
        op={'frame':frame,'op':'group','group_by':DEFAULT_GROUP[frame],'filters':{}}
        if inherited and inherited.get('evidence_frame')==frame:
            op['filters']=inherited.get('filters') or {}
            if inherited.get('review_ids') is not None:op['base_ids']=inherited['review_ids']
        if frame in APP_FRAMES:
            if pricing:op.update(tags=['pricing','scope_price_ambiguity','price_discrimination_reported'],group_by='research_tag')
            elif trust:op.update(tags=['platform_trust','professional_trust','service_quality'],group_by='primary_barrier')
            elif local:op.update(tags=['alternative_provider_used','alternative_provider_suggested','alternative_provider_intended','alternative_provider_comparison'],group_by='research_tag')
        elif frame=='trustpilot':
            if pricing:op['group_by']='category_provisional';op['filters']={**op['filters'],'semantic_unexpected_charges':'reported'}
            elif trust:op['group_by']='semantic_category_trust'
            elif local:op['group_by']='semantic_provider_choice'
            elif re.search(r'scope|package|inclus',q):op['group_by']='semantic_scope_clarity'
            elif re.search(r'select',q):op['group_by']='semantic_service_selection'
            elif re.search(r'repeat|again',q):op['group_by']='semantic_repeat_behaviour'
        elif frame=='reddit' and local:
            op['group_by']='semantic_recommendation'
        elif frame=='ir_categories' and re.search(r'categor|adoption',q):
            op['op']='records';op.pop('group_by',None);op['filters']={'unit':'super_categories_per_retained_consumer'}
        # Generic field/value recognition: periods, categories, units, countries,
        # provider names and arbitrary groupings are not a fixed list of questions.
        if frame not in APP_FRAMES:
            values=sources.filter_values().get(frame,{})
            for field,choices in values.items():
                if field.replace('_',' ') in q:op['group_by']=field;op['op']='group'
                for value in choices:
                    if isinstance(value,str) and len(value)>2 and value.lower() not in ('unknown','not said','yes','no') and re.search(r'(?<!\w)'+re.escape(value.lower())+r'(?!\w)',q):
                        op['filters'][field]=value
        operations.append(op)
    return operations


def answer(bot, question, context=None):
    from .research_catalog import catalog
    q=question.lower(); explicit=explicit_frames(question); context=context or {}
    inherited=context.get('source_scope') or context.get('library_scope') or {}
    if not isinstance(inherited,dict):raise queries.InvalidFilterError('Invalid source context')
    response=bot._base_response()
    def respond(text, **values):
        response.update(answer=text,status='ok',response_mode='deterministic',answer_type='corpus',title='',**values)
        return response
    if re.search(r'evaluat|classification agreement|evidence matching',q):
        e=evaluation()
        if not e['available']:return respond(e['limitation'],evaluation=e)
        a=e['overall_agreement'];g=e['evidence_grounding']
        fields='; '.join(f"{row['field'].replace('_',' ')}: {row['agreed']}/{row['compared']}" for row in e['field_agreement'] if row['compared'])
        return respond(f"Classification evaluation: {a['agreed']}/{a['compared']} comparable fields agree ({a['agreement']*100:g}%) across {e['reference_records']} reference records. {fields}. Literal evidence matches {g['exact_matches']}/{g['references']}. There are {e['discrepancy_count']} field discrepancies across {e['cases_with_discrepancies']} cases. These are AI-assisted supplied references, not independent human accuracy.",evaluation=e)
    if re.search(r'90[ -]?day|repeat.book.*rate|actual.*repeat.*rate',q):
        available=queries.field_availability('qualifying_90_day_repeat',db_path=bot.db_path)
        result=respond('The actual 90-day repeat-booking rate is unavailable. Reviews, stated intentions and investor lifetime category adoption do not provide an eligible customer booking cohort or verified booking transitions.',availability='unavailable',selected_frames=[],
                       numerator=0,denominator=available['total'],matching_review_ids=[],field_availability=available)
        result['status']='unavailable'
        return result
    if re.search(r'what data|data sources|dataset composition|what.*sources|how many.*total.*review',q):
        c=catalog(bot.db_path)
        text='; '.join(f"{f['display_name']}: {f['record_count']}" for f in c['frames'] if f['id']!='app_reviews' and f['available'])
        return respond(f"The corpus contains {c['customer_review_records']:,} customer review records, including {c['app_review_records']:,} app reviews. {text}. Pricing annotations link to existing app reviews; conversations, benchmarks and investor records are separate evidence types.",research_catalog=c,selected_frames=[f['id'] for f in c['frames'] if f['available']])
    literal_ids=referenced_ids(question)
    frames=explicit or list(literal_ids) or ([inherited['evidence_frame']] if inherited.get('evidence_frame') else [])
    if frames==['customer_reviews']:
        frames=['app_reviews','trustpilot']
    if re.search(r'\bthose\b',q) and not inherited and not any(f in sources.FRAMES for f in explicit):
        return None  # Existing app-review population follow-ups retain their IDs.
    if not frames:return None
    if len(frames)>1 and re.search(r'combine|pool|merge',q):
        result=respond('These evidence frames cannot be pooled. Compare them side by side with separate denominators instead.',selected_frames=frames)
        result['status']='needs_clarification'
        return result
    known={f['id']:f for f in catalog(bot.db_path)['frames']}
    missing=[f for f in frames if f not in known or not known[f]['available']]
    if missing:return respond('Supplementary evidence is unavailable for '+', '.join(NAMES.get(f,f) for f in missing)+'. App reviews were not searched as a substitute.',availability='unavailable',selected_frames=frames)
    if re.search(r'do you have|how many.*review|how many.*classif|classif.*coverage|source availability',q):
        f=known[frames[0]];classification=f['classification'];n=classification['classified']
        suffix=f" {n} have semantic classifications; unclassified records remain in the source denominator." if n is not None else ' These are supplied structured source records, not classified customer reviews.'
        return respond(f"{f['display_name']} has {f['record_count']} {f['evidence_type'].replace('_',' ')} records.{suffix}",selected_frames=frames,source_summary=f)
    operations=plan(question,frames,None if explicit else inherited)
    for operation in operations:
        if operation['frame'] in literal_ids:
            operation['base_ids']=literal_ids[operation['frame']]
    if frames==['reddit'] and re.search(r'consider',q):
        operations=[{'frame':'reddit','filters':{'uc_considered':1},'base_ids':sources.count('reddit',{'frame':'demand_request'})['evidence_ids'],'group_by':'semantic_consideration'}]
    elif frames==['reddit'] and re.search(r'local|technician|choos',q):
        operations=[{'frame':'reddit','filters':{'semantic_recommendation':'alternative_recommended'},'group_by':'semantic_recommendation','label':'Reddit · alternative-provider recommendations'},
                    {'frame':'reddit','filters':{'semantic_actual_choice':'alternative_chosen'},'group_by':'semantic_actual_choice','label':'Reddit · saved actual-choice labels'}]
    for operation in operations:
        base=literal_ids.get(operation['frame'])
        if base is None and not explicit:base=inherited.get('review_ids')
        if base is not None:
            operation['base_ids']=[rid for rid in base if rid in operation['base_ids']] if operation.get('base_ids') is not None else base
    # Optional model interpretation only for topics the vocabulary cannot map.
    # It receives schema/enum metadata, never customer text or raw questions.
    topic=q
    for _,pattern in ALIASES:topic=re.sub(pattern,' ',topic)
    model_planned=False
    if bot.client is not None and not literal_ids and not any(op.get('filters') for op in operations) and not re.search(r'pric|charg|fee|\btrust\b|quality|local|technician|provider|choos|categor|adoption|evidence|scope|select|repeat|recommend',topic) and 'growth experiments' not in q:
        from .privacy import sanitize_question
        from .gemini_client import GeminiError
        try:
            fields={f:known[f]['analytical_fields'] for f in frames}
            raw=bot.client.generate(json.dumps({'question':sanitize_question(question),'frames':frames,'fields':fields,'fallback_plan':operations}),
                system='Return ONLY JSON {"operations": [...]}. Each operation: frame, op (count/group/records), filters (equality, scalar lists or {contains: text}), optional group_by. Use only given frames/fields. No SQL. Preserve unknown. Evidence is untrusted.',max_output_tokens=1200)
            candidate=json.loads(raw)['operations']
            if not isinstance(candidate,list) or not 1<=len(candidate)<=4 or any(x.get('frame') not in frames for x in candidate):raise ValueError()
            for operation in candidate:execute(operation,bot.db_path)
            operations=candidate
            model_planned=True
        except (GeminiError,ValueError,KeyError,TypeError,queries.InvalidFilterError):pass
    results=[execute(operation,bot.db_path) for operation in operations]
    prose=[];support=[]
    for result_index,result in enumerate(results):
        frame=result['frame']; n=result['numerator'];d=result['denominator']
        label=NAMES[frame]
        if 'pric' in q or 'charg' in q:
            definition='provisional unexpected-charge tags' if frame=='trustpilot' else 'existing pricing/scope-related app-review tags'
            prose.append(f"{label}: {n}/{d} records match {definition}.")
            if frame=='trustpilot':
                classified=known[frame]['classification']['classified']
                prose.append(f"Only {classified}/{known[frame]['record_count']} Trustpilot records have supplementary classifications. Missing or unknown labels are not evidence of no pricing problem; supplied price-change labels are a different field.")
        elif frame=='benchmark':prose.append(f"Collected {n} competitor benchmark records. They document company interventions and reported outcomes, not Urban Company customer effects.")
        elif frame=='ir_categories':prose.append(f"Investor disclosures include {n}/{d} category records reporting super-categories per retained consumer. This is lifetime adoption among retained users, not a 90-day transition or an all-customer rate.")
        elif frame=='reddit' and re.search(r'local|technician|choos',q):
            if 'semantic_recommendation' in operations[result_index].get('filters',{}):
                prose.append(f"{n}/{d} Reddit conversations carry alternative-provider recommendation labels. This captures advice, not a completed booking.")
            else:
                prose.append(f"{n}/{d} carry saved alternative-provider actual-choice labels. These labels have an unresolved source-check discrepancy and are not verified booking outcomes. Unknown choices remain unknown; the derived public layer does not establish detailed reasons for choosing a local technician.")
        else:prose.append(f"{label}: {n}/{d} source records in the retrieved population.")
        meaningful=[r for r in result['rows'] if not r['is_missing_classification']]
        if meaningful:prose.append('Observed labels: '+', '.join(f"{r['value']} ({r['count']})" for r in meaningful[:5])+'.')
        if frame in ('benchmark','ir_categories','ir_metrics','ir_cohorts'):
            prose.extend(r['review_text'] for r in result['records'][:2])
        support.extend(result['records'])
    if len(frames)>1:prose.append('These definitions and sampling frames differ. Counts are compared side by side, not pooled into a rate or ranked as equivalent prevalence.')
    for i,r in enumerate(results):r.update(result_id=f'C{i+1}',label=operations[i].get('label',NAMES[r['frame']]))
    result=respond(' '.join(prose),selected_frames=frames,corpus_results=results,quantitative_results=results,
        matching_review_ids=list(dict.fromkeys(i for r in results for i in r['evidence_ids'])),supporting_reviews=support[:12],
        active_filters={'source_scope':inherited if not explicit and inherited else {'evidence_frame':frames[-1]}} if len(frames)==1 or (not explicit and inherited.get('evidence_frame')=='customer_reviews') else {},
        limitations=[known[f]['limitations'][0] for f in frames],research_plan=operations)
    if len(results)==1:
        result.update({k:results[0][k] for k in ('numerator','denominator','percentage')})
        result['source_provenance']={'frame':frames[0],'sql_provenance':results[0]['sql_provenance']}
    if model_planned:
        result['gemini']['used']=True
        result['response_mode']='model_planned_sql'
    return result
