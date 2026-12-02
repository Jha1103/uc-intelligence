"""Read-only Evidence Library and deterministic Insights adapters.

No classification, generated SQL, external model requests or raw private fields.
"""
from __future__ import annotations

import contextlib
import json
import re
import os
from pathlib import Path
from functools import lru_cache

from . import queries, research
from .chatbot import redact

EXTRA_FILTERS = {k: k for k in (
    "classification_method", "classification_status", "human_reviewed",
    "requires_human_review", "service_scope", "repeat_intention", "analysis_status")}
SORTS = {"newest": "review_date DESC, review_id", "oldest": "review_date, review_id",
         "rating_low": "rating, review_id", "rating_high": "rating DESC, review_id",
         "review_id": "review_id"}
MISSING = (None, "", "unknown", "unspecified")


@lru_cache(maxsize=1)
def codebook():
    # Read programmatically; never send the research pack to a model/browser.
    data = json.loads((Path(os.environ.get('UC_CONTRACTS_DIR', queries.ROOT / 'UC_Research_Pack')) / 'codebook.json').read_text())
    return {k: data[k] for k in ("hypotheses", "classification_policy", "service_scope_definition",
                                "unit_of_analysis", "codebook_version")}


def filter_values(db_path=None):
    values = queries.available_filter_values(db_path)
    with contextlib.closing(queries._connect(db_path)) as conn:
        for key, col in EXTRA_FILTERS.items():
            values[key] = [r[0] for r in conn.execute(f"SELECT DISTINCT {col} FROM reviews ORDER BY 1")]
    values["hypothesis_relationship"] = ["direct", "adjacent", "contradictory"]
    values["sort"] = list(SORTS)
    return values


def validate_ids(ids):
    if ids is not None and (not isinstance(ids, list) or len(ids) > 10000 or any(
            not isinstance(i, str) or not re.fullmatch(r"uc_[a-f0-9]{24}", i) for i in ids)):
        raise queries.InvalidFilterError("invalid exact review population")
    return ids


def population(spec=None, db_path=None):
    spec = spec or {}
    if not isinstance(spec, dict) or set(spec) - {"query", "filters", "review_ids", "hypothesis_id", "relationship"}:
        raise queries.InvalidFilterError("unknown evidence selection field")
    filters = spec.get("filters") or {}
    if not isinstance(filters, dict) or set(filters) - (queries.ALLOWED_FILTERS | EXTRA_FILTERS.keys()):
        raise queries.InvalidFilterError("unknown evidence filter")
    query = spec.get("query", "")
    if not isinstance(query, str) or len(query) > 300:
        raise queries.InvalidFilterError("search must be at most 300 characters")
    # Existing FTS adapter safely tokenizes original text, with AND semantics.
    base_ids = validate_ids(spec.get("review_ids"))
    if query.strip():
        text_ids = queries.full_text_search(query, limit=1, db_path=db_path)
        # Obtain the complete population using the already safely compiled FTS.
        with contextlib.closing(queries._connect(db_path)) as conn:
            matches = [r[0] for r in conn.execute("SELECT review_id FROM reviews_fts WHERE reviews_fts MATCH ?",
                                                 (text_ids["executed_fts_query"],))]
        if base_ids is not None:
            allowed = set(base_ids)
            matches = [i for i in matches if i in allowed]
        base_ids = matches
    regular = {k: v for k, v in filters.items() if k in queries.ALLOWED_FILTERS}
    # Prevent unrelated stance/hypothesis joins: bind stance to the same ID.
    hid = spec.get("hypothesis_id") or regular.pop("hypothesis", None)
    relationship = spec.get("relationship")
    if "evidence_relationship" in regular:
        stance = regular.pop("evidence_relationship")
        relationship = {"support": "direct", "contradict": "contradictory"}.get(stance)
        if relationship is None:
            raise queries.InvalidFilterError("invalid hypothesis stance")
    if hid is not None and hid not in codebook()["hypotheses"]:
        raise queries.InvalidFilterError("unknown hypothesis")
    if relationship and (not hid or relationship not in ("direct", "adjacent", "contradictory")):
        raise queries.InvalidFilterError("hypothesis relationship requires a hypothesis")
    selected = queries.research_population(filters=regular, base_ids=base_ids, db_path=db_path)
    clauses = ["review_id IN (SELECT value FROM json_each(?))"]
    params = [json.dumps(selected["matching_review_ids"])]
    values = filter_values(db_path)
    for key, value in filters.items():
        if key not in EXTRA_FILTERS:
            continue
        allowed = [0, 1] if key in ("human_reviewed", "requires_human_review") else values[key]
        if isinstance(value, (dict, list)) or value not in allowed:
            raise queries.InvalidFilterError("invalid classification filter")
        clauses.append(f"{EXTRA_FILTERS[key]} = ?")
        params.append(value)
    if hid:
        field = {"direct": "hypothesis_support_json", "adjacent": "hypothesis_related_json",
                 "contradictory": "hypothesis_contradiction_json"}.get(relationship, "hypothesis_related_json")
        if relationship:
            clauses.append(f"EXISTS (SELECT 1 FROM json_each(reviews.{field}) WHERE value = ?)")
            params.append(hid)
            if relationship == "adjacent":
                for col in ("hypothesis_support_json", "hypothesis_contradiction_json"):
                    clauses.append(f"NOT EXISTS (SELECT 1 FROM json_each(reviews.{col}) WHERE value = ?)")
                    params.append(hid)
        else:
            clauses.append("(" + " OR ".join(f"EXISTS (SELECT 1 FROM json_each(reviews.{col}) WHERE value = ?)"
                for col in ("hypothesis_support_json", "hypothesis_related_json", "hypothesis_contradiction_json")) + ")")
            params.extend([hid] * 3)
    with contextlib.closing(queries._connect(db_path)) as conn:
        where = " WHERE " + " AND ".join(clauses)
        count = conn.execute("SELECT COUNT(DISTINCT review_id) FROM reviews" + where, params).fetchone()[0]
        ids = [r[0] for r in conn.execute("SELECT review_id FROM reviews" + where + " ORDER BY review_id", params)]
    return {"count": count, "review_ids": ids, "selection": spec}


def display_review(review_id, db_path=None):
    record = queries.get_review(review_id, db_path)
    keys = ("review_id", "source", "rating", "review_date", "service_categories", "service_subcategories",
            "research_tags", "primary_barrier", "classification_method", "classification_status",
            "classification_uncertainty", "human_reviewed", "requires_human_review", "service_scope",
            "analysis_status", "repeat_intention")
    out = {k: record.get(k) for k in keys}
    # Full original statement, privacy-redacted; no source IDs/URLs/author data.
    text = record.get("review_text") or ""
    out["review_text"] = redact(text, max_chars=len(text))
    from .public_release import enabled
    if enabled():
        from .public_release import manifest
        automatic=manifest().get('privacy_status')=='automated_risk_screened_exceptions_withheld'
        out['text_release_status']=('automatically_screened'if automatic else'approved')if text else'withheld_privacy_exception'
    out["evidence_excerpt"] = redact(record.get("evidence_excerpt"), max_chars=1200)
    out["evidence"] = [{"excerpt": redact(e["excerpt"], max_chars=1200),
                        "field": e["field"], "label": e["label"], "method": e["method"]}
                       for e in record["evidence"]]
    out["hypotheses"] = [{"hypothesis_id": hid, "relationship": relation}
        for hid in codebook()["hypotheses"] for relation, field in (
            ("direct", "hypothesis_support"), ("contradictory", "hypothesis_contradiction"),
            ("adjacent", "hypothesis_related"))
        if hid in record.get(field, []) and not (relation == "adjacent" and
            (hid in record.get("hypothesis_support", []) or hid in record.get("hypothesis_contradiction", [])))]
    return out


def library(spec=None, *, sort="newest", limit=20, offset=0, db_path=None):
    if sort not in SORTS:
        raise queries.InvalidFilterError("invalid sort")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 50 or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise queries.InvalidFilterError("invalid paging")
    pop = population(spec, db_path)
    with contextlib.closing(queries._connect(db_path)) as conn:
        ids = [r[0] for r in conn.execute("SELECT review_id FROM reviews WHERE review_id IN (SELECT value FROM json_each(?)) "
                f"ORDER BY {SORTS[sort]} LIMIT ? OFFSET ?", (json.dumps(pop["review_ids"]), limit, offset))]
    result={**pop, "records": [display_review(i, db_path) for i in ids],
            "limit": limit, "offset": offset, "sort": sort, "has_more": offset + len(ids) < pop["count"]}
    from .evidence_coverage import coverage
    available=coverage(db_path)
    if available:
        result['evidence_coverage']=available
        result['search_status']='privacy_limited'if (spec or {}).get('query')and available['withheld_statements'] else'complete'
    return result


def groups(field, ids=None, db_path=None):
    result = queries.research_population(base_ids=ids, group_by=field, db_path=db_path)
    return {"denominator": result["numerator"], "rows": result["distribution_rates"]}


def methodology(db_path=None):
    summary = queries.dataset_summary(db_path)
    with contextlib.closing(queries._connect(db_path)) as conn:
        collection = list(conn.execute("SELECT MIN(collected_at), MAX(collected_at) FROM reviews").fetchone())
        human_pct = conn.execute("SELECT ROUND(100.0 * SUM(human_reviewed = 1) / COUNT(*), 4) FROM reviews").fetchone()[0]
        methods = [{"method": r[0], "count": r[1]} for r in conn.execute(
            "SELECT classification_method, COUNT(DISTINCT review_id) FROM reviews GROUP BY classification_method")]
    return {"summary": summary, "collection_period": collection,
            "distributions": {field: groups(field, db_path=db_path) for field in ("source", "rating", "service_categories")},
            "classification_methods": methods, "human_validation_percentage": human_pct,
            "classification_methodology": codebook()["classification_policy"]["method"],
            "unit_of_analysis": codebook()["unit_of_analysis"],
            "policies": {k: codebook()["classification_policy"][k] for k in ("missing", "repeat", "evidence", "counts")},
            "scope_definitions": codebook()["service_scope_definition"],
            "deduplication": "Distinct review_id identifies an upstream normalized-text record; identical text from different people may have been deduplicated. It is not a unique customer identifier.",
            "analysis": "SQLite computes counts, distinct IDs and percentages. Gemini interprets bounded redacted evidence only when the chatbot is used; these Insights do not call Gemini.",
            "unavailable": "Actual qualifying 90-day repeat rate, verified membership penetration and causal retention impact are unavailable."}


def insights(filters=None, categories=None, db_path=None):
    filters = filters or {}
    if set(filters) - {"source", "rating", "service_categories_contains"}:
        raise queries.InvalidFilterError("invalid insights filter")
    selected = population({"filters": filters}, db_path)
    comparisons = []
    for category in categories or ["beauty_grooming", "cleaning"]:
        if category not in filter_values(db_path)["service_categories_contains"]:
            raise queries.InvalidFilterError("unknown comparison category")
        scope = {**filters, "service_categories_contains": category}
        ids = population({"filters": scope}, db_path)["review_ids"]
        comparisons.append({"category": category, "selection": {"filters": scope},
                            **groups("primary_barrier", ids, db_path)})
    barriers = groups("primary_barrier", selected["review_ids"], db_path)
    signals = []
    for tag, label, kind in (("negative_repeat_intention", "Explicit negative future-booking intention", "intention"),
        ("positive_repeat_intention", "Explicit positive future-booking intention", "intention"),
        ("recurring_booking_friction", "Recurring booking complaints", "potential_barrier"),
        ("customer_support", "Customer-support complaints/signals", "potential_barrier")):
        pop = population({"filters": {**filters, "research_tags_contains": tag}}, db_path)
        signals.append({"label": label, "kind": kind, "count": pop["count"], "selection": pop["selection"]})
    return {"scope": selected, "barriers": barriers, "comparisons": comparisons, "repeat_signals": signals,
            "scope_distribution": groups("service_category", selected["review_ids"], db_path),
            "limitation": "Review proportions describe records, not customer population metrics or measured retention drivers. Categories overlap. InstaHelp and Native are separate scopes, not core service anchors."}


def hypotheses(db_path=None):
    output = []
    for hid, definition in codebook()["hypotheses"].items():
        relations = {}
        for relationship in ("direct", "adjacent", "contradictory"):
            selection = {"hypothesis_id": hid, "relationship": relationship}
            pop = population(selection, db_path)
            relations[relationship] = {"count": pop["count"], "selection": selection,
                "categories": groups("service_categories", pop["review_ids"], db_path)["rows"],
                "examples": [display_review(i, db_path) for i in pop["review_ids"][:2]]}
        output.append({"hypothesis_id": hid, "statement": definition["statement"],
                       "limitations": definition["rule"], "relationships": relations})
    return {"hypotheses": output, "limitation": "Existing provisional classifications, not new judgments. Adjacent excludes direct and contradictory IDs. Zero direct evidence does not disprove a hypothesis. No confidence scores are inferred."}
