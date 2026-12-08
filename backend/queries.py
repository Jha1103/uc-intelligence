"""Deterministic research query engine (Phase 2).

Every quantitative answer is computed by parameterized SQL over the read-only
database ``data/uc_intelligence.sqlite``. Design rules:

* Counting unit is always ``COUNT(DISTINCT reviews.review_id)`` — review
  records, never unique customers, never retention figures.
* Filters across ``review_tags`` / ``review_categories`` /
  ``review_subcategories`` / ``hypothesis_evidence`` use ``EXISTS`` subqueries,
  so joins can never inflate a count; grouped counts use ``COUNT(DISTINCT)``.
* The denominator is always the caller-specified scope — never implicitly the
  whole dataset (e.g. single-bathroom gap: numerator = cleaning reviews tagged
  ``single_bathroom_gap``, denominator = all cleaning reviews).
* Zero matching records (``status="zero"``) is distinguished from unavailable
  information (``status="unavailable"``: the underlying field has no observed
  values in the scope, e.g. ``qualifying_90_day_repeat`` is ``unknown`` for
  every record).
* Filter fields are strictly allowlisted; column/table names come only from
  internal maps, values only via bound parameters. Anything else raises
  ``InvalidFilterError``.
* Connections open with ``mode=ro`` — the engine cannot modify the database.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import re
import sqlite3
from functools import lru_cache
from pathlib import Path
from .answer_quality import MISSING_CLASSIFICATIONS
from . import snapshots

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = ROOT / "data" / "uc_intelligence.sqlite"
RESEARCH_FINDINGS_PATH = ROOT / "UC_Research_Pack" / "research_findings.json"


class InvalidFilterError(ValueError):
    """Unknown filter field, malformed value, or invalid paging argument."""


class ReviewNotFoundError(KeyError):
    """Requested review_id does not exist in the database."""


class DatabaseNotFoundError(FileNotFoundError):
    """SQLite database file is missing."""


# --- allowlisted filter vocabulary -----------------------------------------
# scalar equality filters: public key -> reviews column (internal names only)
SCALAR_FILTERS: dict[str, str] = {
    "source": "source",
    "rating": "rating",
    "primary_barrier": "primary_barrier",
    "journey_stage": "journey_stage",
    "behavioural_outcome": "behavioural_outcome",
    "recipient": "recipient",
    "alternative_provider_usage": "alternative_provider_usage",
    "qualifying_90_day_repeat": "qualifying_90_day_repeat",
    "service_category": "service_category",
    "service_subcategory": "service_subcategory",
}
# membership filters: public key -> (child table, child column)
EXISTS_FILTERS: dict[str, tuple[str, str]] = {
    "research_tags_contains": ("review_tags", "tag"),
    "research_tag": ("review_tags", "tag"),
    "service_categories_contains": ("review_categories", "category"),
    "service_subcategories_contains": ("review_subcategories", "subcategory"),
    "service_subcategory_contains": ("review_subcategories", "subcategory"),
    "hypothesis": ("hypothesis_evidence", "hypothesis_id"),
    "evidence_relationship": ("hypothesis_evidence", "stance"),
}
# JSON-array membership filters: public key -> reviews column
JSON_FILTERS: dict[str, str] = {
    "hypothesis_related_contains": "hypothesis_related_json",
    "hypothesis_support_contains": "hypothesis_support_json",
    "hypothesis_contradiction_contains": "hypothesis_contradiction_json",
}
DATE_FROM_KEY = "review_date_from"
DATE_TO_KEY = "review_date_to"

ALLOWED_FILTERS: frozenset[str] = frozenset(
    set(SCALAR_FILTERS) | set(EXISTS_FILTERS) | set(JSON_FILTERS)
    | {DATE_FROM_KEY, DATE_TO_KEY}
)

# grouped-count dimensions: name -> spec
GROUPABLE: dict[str, tuple] = {
    **{k: ("column", v) for k, v in SCALAR_FILTERS.items()},
    "customer_segment": ("column", "customer_segment"),
    "customer_stage": ("column", "customer_stage"),
    "repeat_intention": ("column", "repeat_intention"),
    "evidence_quality": ("column", "evidence_quality"),
    "review_role": ("column", "review_role"),
    "research_tag": ("child", "review_tags", "tag"),
    "service_categories": ("child", "review_categories", "category"),
    "service_subcategories": ("child", "review_subcategories", "subcategory"),
}

_DATE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2})?(?:[+-]\d{2}:\d{2}|Z)?$"
)
_TOKEN_RE = re.compile(r"[0-9A-Za-z_]+")


# --- helpers ----------------------------------------------------------------
def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Raw read-only connection. Callers must close it; internal call sites
    use ``with contextlib.closing(_connect(...)) as conn:`` (sqlite3's own
    connection context manager only manages transactions, never closes)."""
    path = Path(db_path) if db_path else snapshots.current()['db']
    if not path.is_file():
        raise DatabaseNotFoundError(f"database not found: {path}")
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _normalize_date(key: str, value: object) -> str:
    if not isinstance(value, str) or not _DATE_RE.match(value.strip()):
        raise InvalidFilterError(
            f"{key} must be an ISO date like 2026-11-23 or 2026-11-23T16:16:27+00:00, "
            f"got {value!r}"
        )
    v = value.strip().replace(" ", "T")
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    if key == DATE_TO_KEY:
        if len(v) == 10:            # date only: include the whole day
            v += "T23:59:59+00:00"
        elif not re.search(r"[+-]\d{2}:\d{2}$", v):
            v += "+00:00"           # naive timestamp: stored values carry a tz
    return v


def _require_str(key: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InvalidFilterError(f"{key} must be a non-empty string, got {value!r}")
    return value


def build_where(filters: dict | None) -> tuple[list[str], list]:
    """Translate allowlisted filters into parameterized SQL clauses."""
    if not filters:
        return [], []
    if not isinstance(filters, dict):
        raise InvalidFilterError("filters must be a dict of {filter: value}")
    unknown = sorted(set(filters) - ALLOWED_FILTERS)
    if unknown:
        raise InvalidFilterError(
            f"unknown filter field(s): {unknown}; allowed: {sorted(ALLOWED_FILTERS)}"
        )
    clauses: list[str] = []
    params: list = []
    for key in sorted(filters):          # deterministic clause order
        value = filters[key]
        if key in SCALAR_FILTERS:
            col = SCALAR_FILTERS[key]
            if key == "rating":
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise InvalidFilterError(f"rating must be a number, got {value!r}")
                clauses.append(f"reviews.{col} = ?")
            else:
                _require_str(key, value)
                clauses.append(f"reviews.{col} = ?")
            params.append(value)
        elif key in EXISTS_FILTERS:
            table, col = EXISTS_FILTERS[key]
            _require_str(key, value)
            clauses.append(
                f"EXISTS (SELECT 1 FROM {table} ef WHERE ef.review_id = reviews.review_id"
                f" AND ef.{col} = ?)"
            )
            params.append(value)
        elif key in JSON_FILTERS:
            col = JSON_FILTERS[key]
            _require_str(key, value)
            clauses.append(
                f"EXISTS (SELECT 1 FROM json_each(reviews.{col}) je WHERE je.value = ?)"
            )
            params.append(value)
        else:                            # date range
            params.append(_normalize_date(key, value))
            if key == DATE_FROM_KEY:
                clauses.append("reviews.review_date >= ?")
            else:
                clauses.append("reviews.review_date <= ?")
    return clauses, params


def _where_sql(clauses: list[str]) -> str:
    return (" WHERE " + " AND ".join(clauses)) if clauses else ""


def _merge_scope_and_numerator(scope: dict, numerator: dict) -> dict:
    conflict = sorted(k for k in scope if k in numerator and scope[k] != numerator[k])
    if conflict:
        raise InvalidFilterError(
            f"filter(s) {conflict} conflict between numerator and denominator scope"
        )
    return {**scope, **numerator}


def _check_paging(limit: object, offset: object) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not (1 <= limit <= 1000):
        raise InvalidFilterError(f"limit must be an int in [1, 1000], got {limit!r}")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise InvalidFilterError(f"offset must be an int >= 0, got {offset!r}")


@lru_cache(maxsize=1)
def research_metadata() -> dict:
    """count_unit / limitations / dataset_version from the research snapshot."""
    import os
    path = Path(os.environ.get('UC_RESEARCH_METADATA', RESEARCH_FINDINGS_PATH))
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "dataset_version": data.get("dataset_version"),
        "codebook_version": data.get("codebook_version"),
        "count_unit": data.get("count_unit"),
        "limitations": data.get("limitations", []),
    }


def _research_meta() -> dict:
    return research_metadata()


# --- public API -------------------------------------------------------------
def dataset_version(db_path: str | Path | None = None) -> str:
    """Dataset version actually present in the database (single value)."""
    with contextlib.closing(_connect(db_path)) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='publication_metadata'").fetchone():
            return conn.execute("SELECT version FROM publication_metadata").fetchone()[0]
        rows = conn.execute(
            "SELECT DISTINCT dataset_version FROM reviews").fetchall()
    if len(rows) != 1:
        raise RuntimeError(f"expected exactly 1 dataset_version, found {len(rows)}")
    return rows[0][0]


def dataset_summary(db_path: str | Path | None = None) -> dict:
    """High-level dataset facts (all recomputed from SQLite)."""
    with contextlib.closing(_connect(db_path)) as conn:
        total = conn.execute(
            "SELECT COUNT(DISTINCT review_id) FROM reviews").fetchone()[0]
        sources = {r[0]: r[1] for r in conn.execute(
            "SELECT source, COUNT(DISTINCT review_id) FROM reviews "
            "GROUP BY source ORDER BY source")}
        date_range = conn.execute(
            "SELECT MIN(review_date), MAX(review_date) FROM reviews").fetchone()
        human = conn.execute(
            "SELECT COUNT(DISTINCT review_id) FROM reviews WHERE human_reviewed = 1"
        ).fetchone()[0]
        tag_count = conn.execute(
            "SELECT COUNT(DISTINCT tag) FROM review_tags").fetchone()[0]
        ev_rows = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
        hyp_rows = conn.execute(
            "SELECT COUNT(*) FROM hypothesis_evidence").fetchone()[0]
    meta = _research_meta()
    return {
        "dataset_version": dataset_version(db_path),
        "total_reviews": total,
        "source_counts": sources,
        "review_date_range": [date_range[0], date_range[1]],
        "rating_distribution": grouped_counts("rating", db_path=db_path),
        "service_category_counts": grouped_counts(
            "service_categories", db_path=db_path),
        "distinct_research_tags": tag_count,
        "evidence_rows": ev_rows,
        "hypothesis_evidence_rows": hyp_rows,
        "human_reviewed_reviews": human,
        "count_unit": meta["count_unit"],
        "limitations": meta["limitations"],
    }


def available_filter_values(db_path: str | Path | None = None) -> dict:
    """Distinct values every allowlisted filter can take (from the DB)."""
    out: dict[str, object] = {}
    with contextlib.closing(_connect(db_path)) as conn:
        for key in ("source", "rating", "primary_barrier", "journey_stage",
                    "behavioural_outcome", "recipient", "service_category",
                    "service_subcategory", "alternative_provider_usage",
                    "qualifying_90_day_repeat"):
            col = SCALAR_FILTERS[key]
            out[key] = [r[0] for r in conn.execute(
                f"SELECT DISTINCT reviews.{col} FROM reviews "
                f"WHERE reviews.{col} IS NOT NULL ORDER BY 1")]
        for key in ("research_tags_contains", "service_categories_contains",
                    "service_subcategories_contains"):
            table, col = EXISTS_FILTERS[key]
            out[key] = [r[0] for r in conn.execute(
                f"SELECT DISTINCT {col} FROM {table} ORDER BY 1")]
        out["hypothesis"] = [r[0] for r in conn.execute(
            "SELECT DISTINCT hypothesis_id FROM hypothesis_evidence "
            "ORDER BY 1")]
        out["evidence_relationship"] = [r[0] for r in conn.execute(
            "SELECT DISTINCT stance FROM hypothesis_evidence ORDER BY 1")]
        d = conn.execute("SELECT MIN(review_date), MAX(review_date) "
                         "FROM reviews").fetchone()
        out["review_date_range"] = {"min": d[0], "max": d[1]}
    return out


def count_reviews(filters: dict | None = None,
                  db_path: str | Path | None = None) -> int:
    """Distinct review count (numerator base) for the given filters."""
    clauses, params = build_where(filters)
    sql = (f"SELECT COUNT(DISTINCT reviews.review_id) FROM reviews"
           f"{_where_sql(clauses)}")
    with contextlib.closing(_connect(db_path)) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def percentage(numerator: int, denominator: int) -> float | None:
    """Percent with 4-decimal rounding; None when denominator is 0."""
    if denominator == 0:
        return None
    return round(numerator / denominator * 100, 4)


def matching_review_ids(filters: dict | None = None,
                        db_path: str | Path | None = None) -> list[str]:
    clauses, params = build_where(filters)
    sql = (f"SELECT reviews.review_id FROM reviews{_where_sql(clauses)} "
           f"ORDER BY reviews.review_id")
    with contextlib.closing(_connect(db_path)) as conn:
        return [r[0] for r in conn.execute(sql, params)]


def field_availability(field: str, scope: dict | None = None,
                       db_path: str | Path | None = None) -> dict:
    """Distinguish observed values from 'unknown' within a scope.

    A zero numerator over an unavailable field means the information does not
    exist (all records ``unknown``), not that the observed value is zero.
    """
    if field not in SCALAR_FILTERS:
        raise InvalidFilterError(
            f"availability only defined for scalar field {field!r}; "
            f"allowed: {sorted(SCALAR_FILTERS)}")
    col = SCALAR_FILTERS[field]
    scope_clauses, scope_params = build_where(scope)
    total = count_reviews(scope, db_path=db_path)
    known_sql = (f"SELECT COUNT(DISTINCT reviews.review_id) FROM reviews"
                 f"{_where_sql(scope_clauses)}"
                 + (" AND " if scope_clauses else " WHERE ")
                 + f"reviews.{col} IS NOT NULL AND reviews.{col} NOT IN ('unknown', '')")
    with contextlib.closing(_connect(db_path)) as conn:
        known = int(conn.execute(known_sql, scope_params).fetchone()[0])
    return {
        "field": field,
        "scope": dict(scope or {}),
        "total": total,
        "known": known,
        "unknown": total - known,
        "available": known > 0,
        "value_counts": grouped_counts(field, scope, db_path=db_path),
    }


def quantitative_query(numerator_filters: dict | None = None,
                       denominator_scope: dict | None = None,
                       *,
                       unavailable_field: str | None = None,
                       db_path: str | Path | None = None) -> dict:
    """Numerator / denominator / percentage / exact matching review IDs.

    ``denominator_scope`` defines the comparison population (e.g. all cleaning
    reviews); ``numerator_filters`` narrow it (e.g. tagged
    ``single_bathroom_gap``). The scope filters must be contained in — or equal
    to — the numerator filters; conflicting values raise ``InvalidFilterError``.
    """
    scope = dict(denominator_scope or {})
    numerator = dict(numerator_filters or {})
    merged = _merge_scope_and_numerator(scope, numerator)
    den = count_reviews(scope, db_path=db_path)
    num = count_reviews(merged, db_path=db_path) if merged else den
    ids = matching_review_ids(merged, db_path=db_path) if num else []
    pct = percentage(num, den)
    if den == 0:
        status = "empty_scope"
    elif num > 0:
        status = "ok"
    elif unavailable_field:
        avail = field_availability(unavailable_field, scope, db_path=db_path)
        status = "unavailable" if not avail["available"] else "zero"
    else:
        status = "zero"
    meta = _research_meta()
    return {
        "numerator": num,
        "denominator": den,
        "percentage": pct,
        "numerator_filters": numerator,
        "denominator_scope": scope,
        "matching_review_ids": ids,
        "dataset_version": dataset_version(db_path),
        "count_unit": meta["count_unit"],
        "evidence_coverage": list(meta["limitations"]),
        "status": status,
    }


def grouped_counts(group_by: str, filters: dict | None = None, *,
                   db_path: str | Path | None = None) -> list[dict]:
    """Distribution of a dimension: distinct-review counts per value."""
    if group_by not in GROUPABLE:
        raise InvalidFilterError(
            f"unknown group_by {group_by!r}; allowed: {sorted(GROUPABLE)}")
    spec = GROUPABLE[group_by]
    clauses, params = build_where(filters)
    if spec[0] == "column":
        col = spec[1]
        sql = (f"SELECT reviews.{col} AS value, "
               f"COUNT(DISTINCT reviews.review_id) AS cnt FROM reviews"
               f"{_where_sql(clauses)} GROUP BY reviews.{col} "
               f"ORDER BY cnt DESC, value ASC")
    else:
        _, table, col = spec
        sql = (f"SELECT c.{col} AS value, COUNT(DISTINCT c.review_id) AS cnt "
               f"FROM {table} c JOIN reviews ON reviews.review_id = c.review_id"
               f"{_where_sql(clauses)} GROUP BY c.{col} "
               f"ORDER BY cnt DESC, value ASC")
    with contextlib.closing(_connect(db_path)) as conn:
        return [{"value": r[0], "count": int(r[1])}
                for r in conn.execute(sql, params)]


def get_review(review_id: str, db_path: str | Path | None = None) -> dict:
    """Original review record by ID, with tags, categories and evidence."""
    _require_str("review_id", review_id)
    with contextlib.closing(_connect(db_path)) as conn:
        row = conn.execute("SELECT * FROM reviews WHERE review_id = ?",
                           (review_id,)).fetchone()
        if row is None:
            raise ReviewNotFoundError(f"review_id not found: {review_id}")
        rec = {k: row[k] for k in row.keys()}
        for key in [k for k in rec if k.endswith("_json")]:
            rec[key[:-5]] = json.loads(rec.pop(key) or "[]")
        rec["research_tags"] = [r[0] for r in conn.execute(
            "SELECT tag FROM review_tags WHERE review_id = ? ORDER BY tag",
            (review_id,))]
        rec["service_categories"] = [r[0] for r in conn.execute(
            "SELECT category FROM review_categories WHERE review_id = ? "
            "ORDER BY category", (review_id,))]
        rec["service_subcategories"] = [r[0] for r in conn.execute(
            "SELECT subcategory FROM review_subcategories WHERE review_id = ? "
            "ORDER BY subcategory", (review_id,))]
        rec["evidence"] = [
            {"seq": r[0], "excerpt": r[1], "field": r[2], "label": r[3],
             "method": r[4]}
            for r in conn.execute(
                "SELECT seq, excerpt, field, label, method FROM evidence "
                "WHERE review_id = ? ORDER BY seq", (review_id,))]
        rec["hypothesis_evidence"] = [
            {"seq": r[0], "hypothesis_id": r[1], "stance": r[2],
             "evidence_excerpt": r[3], "tags": json.loads(r[4] or "[]")}
            for r in conn.execute(
                "SELECT seq, hypothesis_id, stance, evidence_excerpt, tags_json "
                "FROM hypothesis_evidence WHERE review_id = ? ORDER BY seq",
                (review_id,))]
    return rec


def get_research_tags(review_id: str, db_path: str | Path | None = None) -> list[str]:
    """Review-level research tags for one review (empty list if none)."""
    _require_str("review_id", review_id)
    with contextlib.closing(_connect(db_path)) as conn:
        exists = conn.execute("SELECT 1 FROM reviews WHERE review_id = ?",
                              (review_id,)).fetchone()
        if exists is None:
            raise ReviewNotFoundError(f"review_id not found: {review_id}")
        return [r[0] for r in conn.execute(
            "SELECT tag FROM review_tags WHERE review_id = ? ORDER BY tag",
            (review_id,))]


def matching_reviews(filters: dict | None = None, *, limit: int = 50,
                     offset: int = 0,
                     db_path: str | Path | None = None) -> dict:
    """Paginated matching review IDs with a deterministic order."""
    _check_paging(limit, offset)
    clauses, params = build_where(filters)
    total = count_reviews(filters, db_path=db_path)
    sql = (f"SELECT reviews.review_id FROM reviews{_where_sql(clauses)} "
           f"ORDER BY reviews.review_id LIMIT ? OFFSET ?")
    with contextlib.closing(_connect(db_path)) as conn:
        page = [r[0] for r in conn.execute(sql, [*params, limit, offset])]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "review_ids": page,
        "has_more": offset + len(page) < total,
    }


def full_text_search(query: str, *, limit: int = 50, offset: int = 0,
                     filters: dict | None = None,
                     db_path: str | Path | None = None) -> dict:
    """FTS5 search over original review text; returns real review IDs."""
    _check_paging(limit, offset)
    if not isinstance(query, str):
        raise InvalidFilterError(f"query must be a string, got {query!r}")
    tokens = _TOKEN_RE.findall(query)
    if not tokens:
        raise InvalidFilterError(
            f"search query contains no searchable terms: {query!r}")
    fts_query = " AND ".join(f'"{t}"' for t in tokens)
    clauses, params = build_where(filters)
    fts_pred = ("reviews.review_id IN (SELECT review_id FROM reviews_fts "
                "WHERE reviews_fts MATCH ?)")
    all_clauses = [fts_pred, *clauses]
    all_params = [fts_query, *params]
    total = count_reviews_from(all_clauses, all_params, db_path=db_path)
    sql = (f"SELECT reviews.review_id FROM reviews{_where_sql(all_clauses)} "
           f"ORDER BY reviews.review_id LIMIT ? OFFSET ?")
    with contextlib.closing(_connect(db_path)) as conn:
        page = [r[0] for r in conn.execute(sql, [*all_params, limit, offset])]
    return {
        "query": query,
        "executed_fts_query": fts_query,
        "total": total,
        "limit": limit,
        "offset": offset,
        "review_ids": page,
        "has_more": offset + len(page) < total,
    }


def safe_fts_expression(terms: list[str]) -> str:
    """OR of literal token phrases. Never accept caller FTS grammar.

    Reuses the original FTS token semantics, including punctuation splitting.
    Search terms are data: quotes/operators/column selectors cannot execute.
    """
    if not isinstance(terms, list) or len(terms) > 16:
        raise InvalidFilterError("terms must be a list of at most 16 strings")
    expressions = []
    for term in terms:
        if not isinstance(term, str) or not 1 <= len(term) <= 100:
            raise InvalidFilterError("search term must be 1–100 characters")
        tokens = _TOKEN_RE.findall(term)
        if not tokens or len(tokens) > 12:
            raise InvalidFilterError("search term must contain 1–12 literal tokens")
        expressions.append('"' + " ".join(tokens) + '"')
    return " OR ".join(expressions)


def ranked_text_ids(terms: list[str], allowed_ids: list[str], db_path=None) -> list[str]:
    """Bounded BM25 ranking within a complete, previously computed population."""
    expression = safe_fts_expression(terms)
    if not expression:
        return []
    with contextlib.closing(_connect(db_path)) as conn:
        return [r[0] for r in conn.execute(
            "SELECT review_id FROM reviews_fts WHERE reviews_fts MATCH ? "
            "AND review_id IN (SELECT value FROM json_each(?)) "
            "ORDER BY bm25(reviews_fts), review_id LIMIT 80",
            (expression, json.dumps(allowed_ids)))]


def research_population(*, terms: list[str] | None = None,
                        tags: list[str] | None = None, filters: dict | None = None,
                        base_ids: list[str] | None = None,
                        group_by: str | None = None, db_path=None) -> dict:
    """Exact SQL population: filters AND (literal text OR existing tags).

    Optional base_ids is a bound SQL intersection, not a semantic count of an
    evidence sample. Counts, percentages, distributions and complete IDs are
    evaluated over the whole database. No persistent schema/data changes.
    """
    terms, tags = terms or [], tags or []
    expression = safe_fts_expression(terms)
    if not isinstance(tags, list) or len(tags) > 16 or any(
            not isinstance(t, str) or len(t) > 100 for t in tags):
        raise InvalidFilterError("invalid research tags")
    if group_by is not None and group_by not in GROUPABLE:
        raise InvalidFilterError("invalid grouping")
    clauses, params = research_where(filters)
    alternatives, alternative_params = [], []
    if expression:
        alternatives.append("reviews.review_id IN (SELECT review_id FROM "
                            "reviews_fts WHERE reviews_fts MATCH ?)")
        alternative_params.append(expression)
    if tags:
        placeholders = ",".join("?" for _ in tags)
        alternatives.append("EXISTS (SELECT 1 FROM review_tags rt WHERE "
                            "rt.review_id = reviews.review_id AND "
                            f"rt.tag IN ({placeholders}))")
        alternative_params.extend(tags)
    if alternatives:
        clauses.append("(" + " OR ".join(alternatives) + ")")
        params.extend(alternative_params)
    if base_ids is not None:
        if not isinstance(base_ids, list) or len(base_ids) > 10000 or any(
                not isinstance(i, str) or len(i) > 100 for i in base_ids):
            raise InvalidFilterError("invalid base IDs")
        clauses.append("reviews.review_id IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(base_ids))
    where = _where_sql(clauses)
    with contextlib.closing(_connect(db_path)) as conn:
        row = conn.execute(
            f"SELECT COUNT(DISTINCT reviews.review_id) FROM reviews{where}",
            params).fetchone()
        count = int(row[0])
        ids = [r[0] for r in conn.execute(
            f"SELECT reviews.review_id FROM reviews{where} ORDER BY reviews.review_id",
            params)]
        # Denominator is the defined filtered/base population, not the corpus
        # by default when the caller is continuing an earlier search.
        scope_clauses, scope_params = research_where(filters)
        if base_ids is not None:
            scope_clauses.append("reviews.review_id IN (SELECT value FROM json_each(?))")
            scope_params.append(json.dumps(base_ids))
        denominator = int(conn.execute(
            "SELECT COUNT(DISTINCT reviews.review_id) FROM reviews" +
            _where_sql(scope_clauses), scope_params).fetchone()[0])
        percentage_value = conn.execute(
            "SELECT ROUND(100.0 * ? / NULLIF(?, 0), 4)",
            (count, denominator)).fetchone()[0]
        distribution, distribution_rates = [], []
        if group_by:
            spec = GROUPABLE[group_by]
            if spec[0] == "column":
                expr, join = f"reviews.{spec[1]}", ""
            else:
                expr = f"group_values.{spec[2]}"
                join = (f" JOIN {spec[1]} group_values ON "
                        "group_values.review_id = reviews.review_id")
            rows = conn.execute(
                f"SELECT {expr}, COUNT(DISTINCT reviews.review_id), "
                "ROUND(100.0 * COUNT(DISTINCT reviews.review_id) / NULLIF(?, 0), 4) FROM reviews"
                f"{join}{where} GROUP BY {expr} ORDER BY 2 DESC, 1", [count, *params]).fetchall()
            distribution = [{"value": r[0], "count": int(r[1])} for r in rows]
            distribution_rates = [{"value": r[0], "count": int(r[1]),
                                   "denominator": count, "percentage": r[2],
                                   "is_missing_classification": r[0] in MISSING_CLASSIFICATIONS}
                                  for r in rows]
    return {"numerator": count, "denominator": denominator,
            "percentage": percentage_value, "matching_review_ids": ids,
            "distribution": distribution, "distribution_rates": distribution_rates,
             "group_by": group_by, "executed_fts_query": expression,
            "sql_provenance": {"numerator_ids_sql": f"SELECT reviews.review_id FROM reviews{where} ORDER BY reviews.review_id",
                               "numerator_ids_parameters": params,
                               "denominator_sql": "SELECT COUNT(DISTINCT reviews.review_id) FROM reviews" + _where_sql(scope_clauses),
                               "denominator_parameters": scope_params},
            "criteria": {"terms": terms, "tags": tags, "filters": filters or {},
                         **({"base_ids": base_ids} if base_ids is not None else {})},
            "status": "empty_scope" if not denominator else "ok" if count else "zero"}


def research_where(filters: dict | None) -> tuple[list[str], list]:
    """Research filters add bounded OR-values to the existing scalar compiler.

    This leaves the original public query engine's equality contract intact.
    AND across fields, OR within an array; still bound parameters exclusively.
    """
    if not filters:
        return [], []
    if not isinstance(filters, dict):
        raise InvalidFilterError("filters must be an object")
    clauses, params = [], []
    for key, value in sorted(filters.items()):
        values = value if isinstance(value, list) else [value]
        if not 1 <= len(values) <= 10:
            raise InvalidFilterError("filter alternatives must have 1–10 values")
        alternatives = []
        for item in values:
            part, bound = build_where({key: item})
            alternatives.append(" AND ".join(part))
            params.extend(bound)
        clauses.append("(" + " OR ".join(alternatives) + ")")
    return clauses, params


def customer_problem_populations(filters=None, base_ids=None, db_path=None):
    """Complete mutually-exclusive primary-barrier distribution and exact IDs.

    Coverage is kept separate. Each proportion uses the same named scope,
    including records with missing classifications in the denominator.
    """
    result = research_population(filters=filters, base_ids=base_ids,
                                 group_by="primary_barrier", db_path=db_path)
    populations = []
    for row in result["distribution_rates"]:
        if row["is_missing_classification"]:
            continue
        selected = research_population(filters={**(filters or {}), "primary_barrier": row["value"]},
                                       base_ids=base_ids, db_path=db_path)
        populations.append({**row, "matching_review_ids": selected["matching_review_ids"],
                            "filters": {**(filters or {}), "primary_barrier": row["value"]}})
    return {"denominator": result["numerator"], "problems": populations,
            "coverage": [row for row in result["distribution_rates"] if row["is_missing_classification"]],
            "definition": "One primary barrier per classified review; unlike overlapping research tags. Missing classifications remain in the scope denominator, not the problem ranking."}


def count_reviews_from(clauses: list[str], params: list, *,
                       db_path: str | Path | None = None) -> int:
    """Distinct count for pre-built clauses (internal composition helper)."""
    sql = f"SELECT COUNT(DISTINCT reviews.review_id) FROM reviews{_where_sql(clauses)}"
    with contextlib.closing(_connect(db_path)) as conn:
        return int(conn.execute(sql, params).fetchone()[0])


def hypothesis_evidence(hypothesis_id: str, stance: str | None = None,
                        filters: dict | None = None, *, limit: int = 200,
                        offset: int = 0,
                        db_path: str | Path | None = None) -> dict:
    """Supporting / contradictory evidence rows for a hypothesis.

    ``stance`` selects one relationship ('support' or 'contradict'); omit it
    for all rows. Extra ``filters`` scope rows to matching reviews.
    """
    _require_str("hypothesis_id", hypothesis_id)
    _check_paging(limit, offset)
    if stance is not None:
        _require_str("stance", stance)
    clauses, params = build_where(filters)
    base = ["he.hypothesis_id = ?"]
    base_params: list = [hypothesis_id]
    if stance is not None:
        base.append("he.stance = ?")
        base_params.append(stance)
    join = " FROM hypothesis_evidence he JOIN reviews ON reviews.review_id = he.review_id"
    where = _where_sql([*clauses, *base])
    with contextlib.closing(_connect(db_path)) as conn:
        total = int(conn.execute(
            f"SELECT COUNT(DISTINCT he.id){join}{where}",
            [*params, *base_params]).fetchone()[0])
        counts = {r[0]: int(r[1]) for r in conn.execute(
            f"SELECT he.stance, COUNT(DISTINCT he.id){join}"
            f"{_where_sql([*clauses, 'he.hypothesis_id = ?'])}",
            [*params, hypothesis_id])}
        rows = [
            {"review_id": r[0], "stance": r[1], "evidence_excerpt": r[2],
             "tags": json.loads(r[3] or "[]"), "source": r[4],
             "rating": r[5], "review_date": r[6]}
            for r in conn.execute(
                f"SELECT he.review_id, he.stance, he.evidence_excerpt, "
                f"he.tags_json, reviews.source, reviews.rating, "
                f"reviews.review_date{join}{where} "
                f"ORDER BY he.review_id, he.seq LIMIT ? OFFSET ?",
                [*params, *base_params, limit, offset])]
    return {
        "hypothesis_id": hypothesis_id,
        "stance_filter": stance,
        "total": total,
        "stance_counts": counts,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
        "rows": rows,
    }
