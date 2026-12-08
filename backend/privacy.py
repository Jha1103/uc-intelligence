"""Conservative privacy triage, NOT comprehensive anonymization or approval."""
import re

PATTERNS = {
    'email': r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}',
    'phone_or_identifier': r'\+?\d[\d ().-]{6,}\d',
    'username': r'(?<!\w)@[A-Za-z0-9_.]+|https?://\S+',
    'address_or_precise_location': r'\b(?:flat|apartment|tower|floor|house|sector|block|street|road|lane|society|pincode|pin code|landmark|near|opposite)\b',
    'booking_or_payment_id': r'\b(?:order|booking|transaction|payment|upi|utr|invoice|reference|account|refund)\s*(?:id|no|number|#|:)?\s*[A-Za-z0-9-]{4,}',
    'possible_name': r'\b(?:Mr|Mrs|Ms|Miss|Dr|Shri|name is|named|technician|professional|beautician|therapist)\.?\s+[A-Z][a-z]+|\b[A-Z][a-z]+\s+[A-Z][a-z]+\b',
    'sensitive_context': r'\b(?:pregnan\w*|disease|diagnos\w*|cancer|disabil\w*|sexual\w*|assault|religio\w*|caste|salary|bank|medical|illness|child|daughter|son|wife|husband|divorc\w*)\b',
}


def findings(text):
    return [name for name, pattern in PATTERNS.items() if re.search(pattern, text or '', re.I if name != 'possible_name' else 0)]


def suggested_text(text):
    """Private reviewer aid only. Names/addresses may be missed: NEVER auto-approve."""
    out = text
    for name, pattern in PATTERNS.items():
        out = re.sub(pattern, '[' + name.upper() + ']', out, flags=re.I if name != 'possible_name' else 0)
    return out


def sanitize_question(text):
    """External-AI boundary uses a closed research vocabulary, not regex alone.

    Unknown words, digits, names, addresses and user identifiers never go to Gemini.
    Loss of specificity is deliberate; this is not a claim of anonymization.
    """
    from .explorer import codebook
    words = set('what are the biggest top largest most common reported customer problems complaints issues about compare how many reviews have been collected actual repeat rate ninety day evidence exists anything do customers report pricing beauty cleaning uc plus membership detan de tan facial support booking bookings cancelled increase should investigate service services why using alternatives positive negative only google play apple app store show original contradictory supports hypothesis coordination selection household category professional quality cleaning problems salon'.split())
    words.update('trustpilot reddit competitor benchmarks benchmark investor disclosures disclosure earnings annotations considered consideration recommendations recommended recommendation intention intended choice chosen actually chose cohorts cohort categories scope clarity unclear unexpected charges behaviour'.split())
    words.update('acquisition retention growth experiments experiment programmes programs referrals referral loyalty incentives cashback discounts subscription subscriptions partnerships advertising campaigns interventions outcomes quarterly annual lifetime margin revenue adoption frequency period periods distribution grouped country countries conversion cancellations reliability repeat rebooking'.split())
    from . import queries
    for key, values in queries.available_filter_values().items():
        if isinstance(values, list):
            for value in values:
                words.update(re.findall(r'[a-z]+', str(value).lower()))
    # Never forward arbitrary strings merely because they look like a name or ID.
    return ' '.join(w for w in re.findall(r'[A-Za-z]+', text.lower()) if w in words)[:1200] or 'Explain the available research dataset.'
