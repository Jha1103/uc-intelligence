"""Public availability is not a negative research result. Counts remain SQL-based."""
import contextlib
from . import queries, public_release


def coverage(db_path=None):
    if not public_release.enabled():return None
    with contextlib.closing(queries._connect(db_path))as c:
        total,approved,withheld=c.execute("SELECT count(*),sum(review_text!=''),sum(review_text='') FROM reviews").fetchone()
    return {'classified_reviews':total,'approved_public_statements':approved or 0,
        'released_public_statements':approved or 0,
        'human_approved_public_statements':public_release.manifest().get('human_approved_text_records',approved or 0),
        'release_method':public_release.manifest().get('privacy_status'),
        'withheld_statements':withheld or 0,'text_search_scope':'released_sanitized_statements_only',
        'text_search_complete':not bool(withheld),'classifications_complete':True}
