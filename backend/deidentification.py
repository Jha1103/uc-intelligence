"""Local risk-based text release policy. Not guaranteed anonymization/human review.

spaCy is loaded only by local screening tools, never by the hosted research app.
Unresolved sensitive context, unsupported scripts, residual detections and texts
without useful remaining context are withheld. No review text leaves this process.
"""
import hashlib
import re
import unicodedata

POLICY='uc-local-deid-v2'
TOKEN='[REDACTED]'
BRANDS={'urban company','urbancompany','uc','uc plus','google play','apple app store'}
SENSITIVE=re.compile(r'\b(?:pregnan\w*|diagnos\w*|cancer|disease|disabil\w*|sexual\w*|assault|caste|religio\w*|medical|illness|salary|password|otp|aadhaar|aadhar|passport|ifsc|ssn|suicid\w*|pan card|bank account)\b',re.I)
PATTERNS={
 'email':r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',
 'contact_or_link':r'(?<!\w)@[\w.-]+|(?:https?://|www\.)\S+',
 'phone_or_identifier':r'\+?\d[\d ().-]{5,}\d',
 'identifier':r'\b(?:booking|order|payment|transaction|invoice|reference|account|upi|utr)\s*(?:id|no\.?|number|#|:)\s*[A-Za-z0-9@._/-]+',
 'address':r'\b(?:flat|apartment|tower|house\s*(?:no|number)|sector|block|street|road|lane|society|pincode|pin code|landmark|opposite)\b[^.!?\n]{0,180}',
 'role_name':r'\b(?:named|name\s+is|mr\.?|mrs\.?|ms\.?|dr\.?|technician|beautician|therapist)\s+[A-Za-z]+(?:\s+[A-Za-z]+){0,1}',
 'family_reference':r'\b(?:wife|husband|daughter|son|child|mother|father)\b',
 'number_or_code':r'\b(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]+\b',
}
COMMON=set('i a the this my very worst good bad excellent great not no never service urban company app please they their had have it would after also when but and as for on in if one we you do so now be its that too best really even there all thank thanks customer cleaning beauty salon booking professional support price pricing refund cancellation cancelled waste horrible pathetic poor amazing awesome unprofessional pathetic unable unable money paid only before since again did still despite today yesterday everytime every first second third totally absolutely highly most more much such overall experience'.split())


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
        if nlp is None:
            try:
                import spacy
                nlp=spacy.load('en_core_web_sm',disable=['parser','lemmatizer'])
            except Exception:raise RuntimeError('local_ner_unavailable_gate_closed')from None
        self.nlp=nlp
        self.model='en_core_web_sm-'+str(nlp.meta.get('version','unknown'))

    def detections(self,text):
        # Mask placeholders without shifting offsets or letting NER treat them as people.
        masked=text.replace(TOKEN,'~'*len(TOKEN));found=[]
        for kind,pattern in PATTERNS.items():
            found.extend({'start':m.start(),'end':m.end(),'kind':kind}for m in re.finditer(pattern,masked,re.I))
        for entity in self.nlp(masked).ents:
            if entity.label_ in {'PERSON','ORG','GPE','LOC','FAC','DATE','TIME'}and entity.text.lower().strip()not in BRANDS:
                found.append({'start':entity.start_char,'end':entity.end_char,'kind':'ner_'+entity.label_})
        # App-store reviews frequently omit capitalization. Run an independent
        # case-normalized NER pass, preserving offsets; do not trust case alone.
        normalized=re.sub(r'\b[a-z]',lambda m:m.group().upper(),masked)
        for entity in self.nlp(normalized).ents:
            if entity.label_ in {'PERSON','ORG','GPE','LOC','FAC'}and entity.text.lower().strip()not in BRANDS:
                for token in re.finditer(r'\b[A-Za-z]+\b',masked[entity.start_char:entity.end_char]):
                    start=entity.start_char+token.start();end=entity.start_char+token.end()
                    if token.group().lower()not in COMMON and not any(a<=start<b for a,b in brand_spans(masked)):
                        found.append({'start':start,'end':end,'kind':'normalized_ner_'+entity.label_})
        # Conservative role/preposition-name backstop for low-confidence lowercase
        # entities. Some ordinary uncommon words may also be removed deliberately.
        for match in re.finditer(r'\b(?:by|from|named|technician|professional|therapist|beautician|cleaner|name is)\s+([a-zA-Z]+)',masked,re.I):
            if match.group(1).lower()not in COMMON and not any(a<=match.start(1)<b for a,b in brand_spans(masked)):
                found.append({'start':match.start(1),'end':match.end(1),'kind':'role_name_backstop'})
        for m in re.finditer(r'\b[A-Z][A-Za-z]{2,}\b',masked):
            if m.group().lower()not in COMMON and not any(a<=m.start()<b for a,b in brand_spans(masked)):
                found.append({'start':m.start(),'end':m.end(),'kind':'unresolved_proper_token'})
        return found

    def screen(self,record):
        text=record['review_text'];reasons=[]
        if SENSITIVE.search(text):reasons.append('high_risk_sensitive_context')
        if any(unicodedata.category(c).startswith('L')and'LATIN'not in unicodedata.name(c,'')for c in text):reasons.append('unsupported_script_requires_exception_review')
        if len(text)>30000:reasons.append('text_too_long')
        spans=merge(self.detections(text)) if len(text)<=30000 else []
        sanitized=transform(text,spans)
        second=self.detections(sanitized)if not reasons else []
        if second:reasons.append('residual_identifying_pattern')
        if SENSITIVE.search(sanitized):reasons.append('residual_sensitive_context')
        if len(re.findall(r'\b[A-Za-z]{2,}\b',sanitized.replace(TOKEN,'')))<2:reasons.append('insufficient_nonidentifying_context')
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
            'excerpt_map':excerpts,'redaction_count':len(spans)}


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
