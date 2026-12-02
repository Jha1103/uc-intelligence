"""Local risk-based text release policy. Not guaranteed anonymization/human review.

spaCy is loaded only by local screening tools, never by the hosted research app.
Unresolved sensitive context, unsupported scripts, residual detections and texts
without useful remaining context are withheld. No review text leaves this process.
"""
import hashlib
import re
import unicodedata

POLICY='uc-local-deid-v3'
TOKEN='[REDACTED]'
BRANDS={'urban company','urbancompany','uc','uc plus','google play','apple app store'}
SENSITIVE=re.compile(r'\b(?:pregnan\w*|diagnos\w*|cancer|disease|disabil\w*|sexual\w*|assault|caste|religio\w*|medical|illness|salary|password|otp|aadhaar|aadhar|passport|ifsc|ssn|suicid\w*|pan card|bank account)\b',re.I)
PATTERNS={
 'email':r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',
 'username_or_link':r'(?<!\w)@[\w.-]+|(?:https?://|www\.)\S+',
 'phone':r'(?<!\w)\+?\d(?:[ ().-]*\d){9,14}(?!\w)',
 'labelled_contact':r'\b(?:phone|mobile|contact|call me|whatsapp)\s*(?:number|no\.?)?\s*[:#-]?\s*(?P<value>\+?\d[\d ().-]{5,}\d)',
 'booking_payment_identifier':r'\b(?:booking|order|payment|transaction|invoice|reference|account|upi|utr)\s*(?:id|no\.?|number|#|:)\s*[:#-]?\s*(?P<value>(?=[A-Za-z0-9@._/-]*\d)[A-Za-z0-9@._/-]{4,})',
 'residential_unit':r'\b(?:flat|apartment|apt\.?|house|room|plot)\s*(?:no\.?|number|#)?\s*[:#-]?\s*(?P<value>[A-Za-z]?-?\d+[A-Za-z]?(?:[/\-]\d+[A-Za-z]?)?)\b',
 'labelled_postcode':r'\b(?:pincode|pin code|postal code|zip code)\s*[:#-]?\s*(?P<value>\d{5,6})\b',
 'street_address':r'\b(?i:at|address is|live at|living at)\s+(?P<value>\d+[A-Za-z]?\s+(?:[A-Z][A-Za-z]+\s+){1,3}(?:Road|Street|Lane|Avenue))\b',
}
# POS/NER are evidence, not a rule that all capitalized words/entities are PII.
# These are product/role terms, not a growing list of customer-specific exceptions.
PRODUCT_WORDS=set('urban company urbanclap urbancompany uc plus app google apple play store cleaning beauty salon spa bathroom kitchen home service services technician professional cleaner beautician therapist support customer care team installation repair ac ro washing machine plumbing plumber electrician electrical engineer carpenter carpentry agent representative staff person guy painting subscription membership booking massage facial haircut manicure pedicure makeup waxing threading eyebrows bleach de tan hair pest control housekeeping insta instahelp help native m1 m2 sofa carpet full chimney refrigerator water purifier smart lock laptop tv geyser gas stove appliance wellness grooming'.split())
PRODUCT_WORDS.update('maid helper worker partner servant barber masseur groomer'.split())
PRODUCT_WORDS.update(w+'s'for w in tuple(PRODUCT_WORDS))
FUNCTION_POS={'VERB','AUX','ADJ','ADV','ADP','DET','PRON','PART','CCONJ','SCONJ','NUM','PUNCT'}
NAME_CONTEXT=re.compile(r'\b(?:named|name is|complaint against|mr\.?|mrs\.?|ms\.?|dr\.?|technician|professional|therapist|beautician|cleaner|engineer|electrician|plumber|carpenter|agent|representative|service by|service from|work by|done by)\s+([A-Za-z]+(?:[-\'][A-Za-z]+)?)',re.I)


def digest(text):return hashlib.sha256(text.encode()).hexdigest()


def merge(spans):
    out=[]
    for a,b in sorted((s['start'],s['end'])for s in spans):
        if out and a<=out[-1]['end']:out[-1]['end']=max(b,out[-1]['end'])
        else:out.append({'start':a,'end':b})
    return out


def transform(text,spans):
    previous=0;out=[]
    for s in spans:out.extend((text[previous:s['start']],TOKEN));previous=s['end']
    return ''.join(out)+text[previous:]


class Engine:
    def __init__(self,nlp=None):
        provided=nlp is not None
        if nlp is None:
            try:
                import spacy
                nlp=spacy.load('en_core_web_sm',disable=['lemmatizer'])
            except Exception:raise RuntimeError('local_ner_unavailable_gate_closed')from None
        self.nlp=nlp
        self.model='en_core_web_sm-'+str(nlp.meta.get('version','unknown'))
        try:
            from wordfreq import zipf_frequency
            self.frequency=lambda word:zipf_frequency(word,'en')
        except ImportError:
            if not provided:raise RuntimeError('local_lexical_model_unavailable_gate_closed')from None
            self.frequency=lambda word:0.0  # Synthetic test NER only.

    def detections(self,text):
        # Mask placeholders without shifting offsets or letting NER treat them as people.
        masked=text.replace(TOKEN,'~'*len(TOKEN));found=[]
        for kind,pattern in PATTERNS.items():
            flags=0 if kind=='street_address'else re.I
            for m in re.finditer(pattern,masked,flags):
                start,end=m.span('value')if 'value'in m.re.groupindex else m.span()
                if kind=='phone'and (re.match(r'\d{1,2}[./-]\d{1,2}[./-]\d{4}\b',m.group())or re.search(r'(?:₹|\brs\.?|\binr|\brupees)\s*$',masked[max(0,start-12):start],re.I)):
                    continue
                found.append({'start':start,'end':end,'kind':kind})
        doc=self.nlp(masked)
        romanized=len(set(re.findall(r'\b(?:hai|hain|nahi|nahin|bahut|bohot|kiya|karo|karta|karne|achha|accha|bekar|bekaar|bhut|aata|koi)\b',masked.lower())))>=2
        def tokens(start,end):
            try:return [t for t in doc if t.idx<end and t.idx+len(t.text)>start]
            except TypeError:return []  # Controlled test NER may not expose tokens.
        def ordinary(start,end):
            words=re.findall(r'[A-Za-z]+',masked[start:end].lower())
            ts=tokens(start,end)
            return (bool(words)and all(w in PRODUCT_WORDS for w in words))or any(getattr(t,'pos_','')in FUNCTION_POS for t in ts)
        confirmed=[]
        for entity in doc.ents:
            # Organizations, products, prices, dates and general locations carry
            # research meaning. They are not personal identifiers by themselves.
            if entity.label_!='PERSON':continue
            start,end=entity.start_char,entity.end_char
            edge_words=list(re.finditer(r'[A-Za-z]+',masked[start:end]))
            while edge_words and edge_words[-1].group().lower()in PRODUCT_WORDS:edge_words.pop()
            while edge_words and edge_words[0].group().lower()in PRODUCT_WORDS:edge_words.pop(0)
            if not edge_words:continue
            start,end=start+edge_words[0].start(),start+edge_words[-1].end()
            if ordinary(start,end):continue
            if romanized:
                found.append({'start':start,'end':end,'kind':'ambiguous_transliterated_entity','action':'withhold'})
                continue
            words=re.findall(r'[A-Za-z]+',masked[start:end])
            human=any(m.start(1)==start for m in NAME_CONTEXT.finditer(masked))or bool(re.match(r'\s*[,.:;]?\s*(?:he|she|his|her)\b',masked[end:end+25],re.I))
            ts=tokens(start,end)
            human=human or any(getattr(t,'dep_','')in ('nsubj','nsubjpass')and getattr(getattr(t,'head',None),'text','').lower()in
                {'is','was','were','arrived','came','called','said','did','cleaned','refused','behaved','worked','helped'}for t in ts)
            if re.search(r'\b(?:teach|speak|speaks|speaking|language|understand)\s*$',masked[max(0,start-25):start],re.I):continue
            if not human and re.search(r'\b(?:in|at|near|from)\s*$',masked[max(0,start-12):start],re.I):
                place=self.nlp('The service is available in '+masked[start:end]+'.')
                if any(e.label_ in ('GPE','LOC')and masked[start:end].lower()in e.text.lower()for e in place.ents):continue
            english=bool(words)and all(self.frequency(w.lower())>=3.3 for w in words)
            # A PERSON prediction of ordinary English, e.g. an adjective heading
            # or a language to teach staff, does not establish a person's name.
            if english and not human:continue
            if english:
                ts=tokens(start,end)
                if not any(getattr(t,'pos_','')=='PROPN'for t in ts):continue
            capitalized=all(w[:1].isupper()for w in words)
            if not human and not capitalized:
                found.append({'start':start,'end':end,'kind':'ambiguous_person_entity','action':'withhold'})
                continue
            found.append({'start':start,'end':end,'kind':'person_entity'});confirmed.append(masked[start:end])
        for match in NAME_CONTEXT.finditer(masked):
            start,end=match.span(1);word=match.group(1)
            if word.lower()in PRODUCT_WORDS or ordinary(start,end):continue
            if romanized:
                found.append({'start':start,'end':end,'kind':'ambiguous_transliterated_entity','action':'withhold'})
                continue
            # Normalize ONLY this explicit name candidate, never the full review.
            # Require independent person evidence, not merely a capitalized token.
            candidate=word[:1].upper()+word[1:].lower()
            context=self.nlp('The technician '+candidate+' arrived.')
            person=any(e.label_=='PERSON'and e.start_char<=15 and e.end_char>=15+len(candidate)for e in context.ents)
            if person:
                # Do not reinterpret ordinary nouns as names just because a role
                # precedes them. Explicit name/role evidence must be plausible.
                if self.frequency(word.lower())>=4.2 and not word[:1].isupper():
                    found.append({'start':start,'end':end,'kind':'ambiguous_role_name','action':'withhold'})
                    continue
                found.append({'start':start,'end':end,'kind':'contextual_person_name'});confirmed.append(word)
            elif self.frequency(word.lower())<3.3 and any(getattr(t,'pos_','')in ('PROPN','NOUN')for t in tokens(start,end)):
                found.append({'start':start,'end':end,'kind':'ambiguous_role_name','action':'withhold'})
        # Provider-name lists can be mistagged as locations/organizations by NER.
        # A list plus an explicit human predicate provides independent context.
        for m in re.finditer(r'\b(?:by|with|is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?(?:,\s*[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)+)',masked):
            if not re.search(r'\b(?:they|he|she)\b.{0,30}\b(?:professional|polite|work|good)\b',masked[m.end():m.end()+100],re.I):continue
            for candidate in re.finditer(r'[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?',m.group(1)):
                start=m.start(1)+candidate.start();end=m.start(1)+candidate.end()
                if not ordinary(start,end):found.append({'start':start,'end':end,'kind':'provider_name_list'});confirmed.append(masked[start:end])
        # Repeated names must not escape because NER chooses a different label in
        # another sentence (e.g. a staff name followed by the company acronym).
        for name in set(confirmed):
            for m in re.finditer(r'(?<!\w)'+re.escape(name)+r'(?!\w)',masked,re.I):
                if not any(d['start']==m.start()and d['end']==m.end()for d in found):found.append({'start':m.start(),'end':m.end(),'kind':'repeated_person_name'})
        # Precise residential address descriptions without a separable unit are
        # ambiguous: withhold, rather than deleting a whole complaint clause.
        if re.search(r'\b(?:my address|home address|i live at|i reside at)\b',masked,re.I)and not any(f['kind']in ('residential_unit','street_address')for f in found):
            found.append({'start':0,'end':0,'kind':'unresolved_residential_address','action':'withhold'})
        return found

    def screen(self,record):
        text=record['review_text'];reasons=[]
        if SENSITIVE.search(text):reasons.append('high_risk_sensitive_context')
        if any(unicodedata.category(c).startswith('L')and'LATIN'not in unicodedata.name(c,'')for c in text):reasons.append('unsupported_script_requires_exception_review')
        if len(text)>30000:reasons.append('text_too_long')
        detected=self.detections(text)if len(text)<=30000 else []
        reasons.extend(sorted({f['kind']for f in detected if f.get('action')=='withhold'}))
        redactions=[f for f in detected if f.get('action')!='withhold']
        spans=merge(redactions)
        sanitized=transform(text,spans)
        second=self.detections(sanitized)if not reasons else []
        if second:reasons.append('residual_identifying_pattern')
        # A whole-review NER prediction can miss a repeated name in a long
        # paragraph. Check original-case sentence contexts independently. A
        # disagreement is withheld, never "fixed" by deleting speculative words.
        sentence_conflicts=[]
        if not reasons:
            document=self.nlp(sanitized)
            for sentence in getattr(document,'sents',()):
                if len(sentence.text.strip())==len(sanitized.strip()):continue
                sentence_conflicts.extend(self.detections(sentence.text))
            if sentence_conflicts:reasons.append('sentence_context_privacy_conflict')
        if SENSITIVE.search(sanitized):reasons.append('residual_sensitive_context')
        if not re.search(r'[A-Za-z]',sanitized.replace(TOKEN,'')):reasons.append('insufficient_nonidentifying_context')
        word_spans=list(re.finditer(r'\b\w+\b',text));removed=sum(any(s['start']<w.end()and s['end']>w.start()for s in spans)for w in word_spans)
        density=removed/max(1,len(word_spans))
        if removed>=5 and density>0.35:reasons.append('high_redaction_density')
        released=not reasons
        excerpts={}
        if released:
            candidates=[record.get('evidence_excerpt','')]+[e.get('excerpt','')for e in record.get('evidence',[])]+[e.get('evidence_excerpt','')for e in record.get('hypothesis_evidence',[])]
            for excerpt in candidates:
                mapped=map_excerpt(text,sanitized,spans,excerpt)
                if mapped:excerpts[excerpt]=mapped
        return {'canonical_id':record['review_id'],'original_content_hash':record['content_hash'],
            'source_text_sha256':digest(text),'policy_version':POLICY,'method':'automated_local_deidentification',
            'ner_model':self.model,'human_reviewed':False,'status':'released'if released else'withheld',
            'text':sanitized if released else'','sanitized_sha256':digest(sanitized if released else''),
            'spans':spans,'second_pass':'passed'if released else'withheld','exception_reasons':sorted(set(reasons)),
            'excerpt_map':excerpts,'redaction_count':len(spans),'detections':detected,
            'sentence_check_conflicts':len(sentence_conflicts),
            'original_words':len(word_spans),'redacted_words':removed,'redaction_density':round(density,6)}


def brand_spans(text):
    return [(m.start(),m.end())for name in BRANDS for m in re.finditer(r'\b'+re.escape(name)+r'\b',text,re.I)]


def map_excerpt(original,sanitized,spans,excerpt):
    if not excerpt:return None
    start=original.find(excerpt)
    if start<0:return None
    end=start+len(excerpt)
    if any(s['start']<start<s['end']or s['start']<end<s['end']for s in spans):return None
    def index(pos):return pos+sum(len(TOKEN)-(s['end']-s['start'])for s in spans if s['end']<=pos)
    result=sanitized[index(start):index(end)]
    return result if result and result in sanitized and re.search(r'[A-Za-z]{2,}',result.replace(TOKEN,''))else None


def validate_receipt(record,receipt):
    if (receipt.get('method')!='automated_local_deidentification'or receipt.get('policy_version')!=POLICY or
        receipt.get('canonical_id')!=record['review_id']or receipt.get('original_content_hash')!=record['content_hash']or
        receipt.get('source_text_sha256')!=digest(record['review_text'])or receipt.get('human_reviewed')is not False):raise ValueError('invalid_automated_screening_provenance')
    if receipt['status']=='released':
        if receipt.get('second_pass')!='passed'or receipt.get('exception_reasons')or not receipt.get('ner_model','').startswith('en_core_web_sm-'):raise ValueError('unresolved_automated_screening')
        spans=receipt['spans']
        if spans!=merge(spans)or any(s['start']<0 or s['end']>len(record['review_text'])or s['end']<=s['start']for s in spans):raise ValueError('invalid_redaction_spans')
        if transform(record['review_text'],spans)!=receipt['text']or digest(receipt['text'])!=receipt['sanitized_sha256']:raise ValueError('sanitized_text_hash_mismatch')
        if any(value!=map_excerpt(record['review_text'],receipt['text'],spans,key)for key,value in receipt['excerpt_map'].items()):raise ValueError('invalid_sanitized_excerpt_map')
    elif receipt['status']!='withheld'or receipt['text']:raise ValueError('invalid_screening_status')
    return receipt
