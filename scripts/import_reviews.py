#!/usr/bin/env python3
"""Phase 1: import UC_Research_Pack classified reviews into SQLite.

Contract (UC_Research_Pack/README.md + classification_manifest.json):
  * raw_reviews.jsonl         immutable original export (read-only).
  * classified_reviews.jsonl  canonical one-object-per-review import.
  * Validate every record against classification_schema.json before importing.
  * Upsert keyed by review_id; verify content_hash against the raw export.
  * Normalize array fields into review_tag / review_category / hypothesis_evidence.
  * Build atomically (temp file + os.replace) so a failed import can never
    corrupt an existing database; repeatable runs never duplicate records.
  * Verify every supporting excerpt occurs in the original review text.

Usage:
  uv run python scripts/import_reviews.py [--pack DIR] [--db FILE] [--report FILE]
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

try:
    import jsonschema
except ImportError:  # pragma: no cover
    sys.exit("jsonschema missing — run via: uv run python scripts/import_reviews.py")

ROOT = Path(__file__).resolve().parent.parent

# Every classification_schema.json property must be handled below; the script
# asserts at runtime that these lists cover schema.properties exactly.
SCALAR_FIELDS = [
    "actual_repeat_evidence", "alternative_provider_usage", "analysis_status",
    "app_version", "behavioural_outcome", "classification_method",
    "classification_reason", "classification_status", "classification_uncertainty",
    "classification_version", "collected_at", "content_hash", "customer_segment",
    "customer_stage", "dataset_version", "demand_frequency", "demand_scope",
    "demand_trigger", "evidence_excerpt", "evidence_quality", "evidence_type",
    "human_reviewed", "journey_stage", "language", "pilot_sample",
    "primary_barrier", "primary_customer_problem", "qualifying_90_day_repeat",
    "rating", "recipient", "relationship_evidence", "repeat_intention",
    "repeat_interval_days", "requires_human_review", "review_date", "review_id",
    "review_index", "review_role", "review_text", "service_category",
    "service_scope", "service_subcategory", "source", "source_analysis_status",
    "source_review_id", "source_url",
]
# Array fields normalized into child tables keyed by review_id.
NORMALIZED_ARRAYS = [
    "research_tags", "service_categories", "service_subcategories",
    "evidence", "hypothesis_evidence",
]
# Remaining array fields stored losslessly as JSON text columns.
JSON_ARRAY_FIELDS = [
    "alternative_providers_mentioned", "behavioural_outcomes", "demand_triggers",
    "household_signals", "hypothesis_contradiction", "hypothesis_related",
    "hypothesis_support", "loyalty_signals", "secondary_barriers",
    "service_recipients",
]
BOOL_FIELDS = ("human_reviewed", "requires_human_review", "pilot_sample")

DDL = [
    """CREATE TABLE reviews (
        review_id TEXT PRIMARY KEY,
        source TEXT NOT NULL,
        source_review_id TEXT,
        source_url TEXT,
        rating REAL,
        review_date TEXT,
        review_index INTEGER,
        review_role TEXT,
        review_text TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        app_version TEXT,
        language TEXT,
        collected_at TEXT,
        analysis_status TEXT,
        source_analysis_status TEXT,
        dataset_version TEXT NOT NULL,
        classification_version TEXT,
        classification_method TEXT,
        classification_status TEXT,
        classification_reason TEXT,
        classification_uncertainty TEXT,
        human_reviewed INTEGER,
        requires_human_review INTEGER,
        pilot_sample INTEGER,
        primary_barrier TEXT,
        primary_customer_problem TEXT,
        customer_segment TEXT,
        customer_stage TEXT,
        journey_stage TEXT,
        demand_frequency TEXT,
        demand_scope TEXT,
        demand_trigger TEXT,
        service_scope TEXT,
        service_category TEXT,
        service_subcategory TEXT,
        recipient TEXT,
        behavioural_outcome TEXT,
        repeat_intention TEXT,
        repeat_interval_days REAL,
        qualifying_90_day_repeat TEXT,
        actual_repeat_evidence TEXT,
        alternative_provider_usage TEXT,
        relationship_evidence TEXT,
        evidence_excerpt TEXT,
        evidence_quality TEXT,
        evidence_type TEXT,
        alternative_providers_mentioned_json TEXT,
        behavioural_outcomes_json TEXT,
        demand_triggers_json TEXT,
        household_signals_json TEXT,
        hypothesis_contradiction_json TEXT,
        hypothesis_related_json TEXT,
        hypothesis_support_json TEXT,
        loyalty_signals_json TEXT,
        secondary_barriers_json TEXT,
        service_recipients_json TEXT
    )""",
    """CREATE TABLE review_tags (
        review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE CASCADE,
        tag TEXT NOT NULL,
        PRIMARY KEY (review_id, tag)
    )""",
    """CREATE TABLE review_categories (
        review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE CASCADE,
        category TEXT NOT NULL,
        PRIMARY KEY (review_id, category)
    )""",
    """CREATE TABLE review_subcategories (
        review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE CASCADE,
        subcategory TEXT NOT NULL,
        PRIMARY KEY (review_id, subcategory)
    )""",
    """CREATE TABLE evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE CASCADE,
        seq INTEGER NOT NULL,
        excerpt TEXT NOT NULL,
        field TEXT,
        label TEXT,
        method TEXT,
        UNIQUE (review_id, seq)
    )""",
    """CREATE TABLE hypothesis_evidence (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_id TEXT NOT NULL REFERENCES reviews(review_id) ON DELETE CASCADE,
        seq INTEGER NOT NULL,
        hypothesis_id TEXT NOT NULL,
        stance TEXT,
        evidence_excerpt TEXT NOT NULL,
        tags_json TEXT,
        UNIQUE (review_id, seq)
    )""",
    "CREATE INDEX idx_reviews_source ON reviews(source)",
    "CREATE INDEX idx_reviews_rating ON reviews(rating)",
    "CREATE INDEX idx_reviews_review_date ON reviews(review_date)",
    "CREATE INDEX idx_reviews_primary_barrier ON reviews(primary_barrier)",
    "CREATE INDEX idx_reviews_customer_segment ON reviews(customer_segment)",
    "CREATE INDEX idx_reviews_qualifying_repeat ON reviews(qualifying_90_day_repeat)",
    "CREATE INDEX idx_review_tags_tag ON review_tags(tag)",
    "CREATE INDEX idx_review_tags_review_id ON review_tags(review_id)",
    "CREATE INDEX idx_review_categories_category ON review_categories(category)",
    "CREATE INDEX idx_review_categories_review_id ON review_categories(review_id)",
    "CREATE INDEX idx_review_subcategories_subcategory ON review_subcategories(subcategory)",
    "CREATE INDEX idx_evidence_review_id ON evidence(review_id)",
    "CREATE INDEX idx_hypothesis_evidence_review_id ON hypothesis_evidence(review_id)",
    "CREATE INDEX idx_hypothesis_evidence_hypothesis_id ON hypothesis_evidence(hypothesis_id)",
    """CREATE VIRTUAL TABLE reviews_fts USING fts5(
        review_id UNINDEXED, review_text, tokenize='unicode61'
    )""",
]

CHILD_COUNT_TABLES = [
    "review_tags", "review_categories", "review_subcategories",
    "evidence", "hypothesis_evidence",
]


class ImportFailed(Exception):
    pass


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    out = []
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ImportFailed(f"{path.name} line {line_no}: invalid JSON ({e})")
    return out


def compact(msg: str) -> None:
    print(f"[import] {msg}", flush=True)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Import classified reviews into SQLite")
    p.add_argument("--pack", type=Path, default=ROOT / "UC_Research_Pack")
    p.add_argument("--db", type=Path, default=ROOT / "data" / "uc_intelligence.sqlite")
    p.add_argument("--report", type=Path, default=ROOT / "reports" / "import_reconciliation.json")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    t0 = time.monotonic()
    failures: list[str] = []
    report: dict = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "status": "fail",
        "pack": str(args.pack),
        "database": str(args.db),
        "failures": [],
    }
    tmp_db: Path | None = None

    def fail(msg: str) -> None:
        failures.append(msg)

    try:
        pack = args.pack
        required = ["raw_reviews.jsonl", "classified_reviews.jsonl",
                    "classification_schema.json", "classification_manifest.json"]
        missing_files = [n for n in required if not (pack / n).is_file()]
        if missing_files:
            raise ImportFailed(f"pack missing files: {missing_files}")

        # ---- pack read-only fingerprint (before) ----
        pack_files = sorted(p for p in pack.iterdir() if p.is_file())
        pre_hash = {p.name: sha256_file(p) for p in pack_files}

        manifest = json.loads((pack / "classification_manifest.json").read_text(encoding="utf-8"))
        schema = json.loads((pack / "classification_schema.json").read_text(encoding="utf-8"))
        report["dataset_version"] = manifest.get("dataset_version")
        report["classification_version"] = manifest.get("classification_version")

        # ---- 1. file-level contract: SHA-256 of inputs vs manifest ----
        file_checks = {}
        for name, key in (("raw_reviews.jsonl", "raw_export_sha256"),
                          ("classified_reviews.jsonl", "classified_jsonl_sha256")):
            computed = pre_hash[name]
            expected = manifest.get(key)
            match = computed == expected
            file_checks[name] = {"computed": computed, "expected": expected, "match": match}
            if not match:
                fail(f"{name} sha256 does not match manifest.{key}")
        report["input_file_sha256"] = file_checks
        compact(f"file contract: raw sha ok={file_checks['raw_reviews.jsonl']['match']}, "
                f"classified sha ok={file_checks['classified_reviews.jsonl']['match']}")

        # ---- 2. schema coverage assertion (schema drift guard) ----
        props = set(schema.get("properties", {}))
        covered = set(SCALAR_FIELDS) | set(NORMALIZED_ARRAYS) | set(JSON_ARRAY_FIELDS)
        if props != covered:
            fail(f"schema properties not covered by import mapping: "
                 f"unmapped={sorted(props - covered)}, extra={sorted(covered - props)}")

        # ---- 3. load raw (original records) ----
        raw_records = load_jsonl(pack / "raw_reviews.jsonl")
        raw_by_id: dict[str, dict] = {}
        raw_dup_ids: list[str] = []
        for r in raw_records:
            rid = r.get("review_id")
            if rid in raw_by_id:
                raw_dup_ids.append(rid)
            else:
                raw_by_id[rid] = r
        if raw_dup_ids:
            fail(f"duplicate review_id in raw export: {len(raw_dup_ids)}")

        # ---- 4. load classified records ----
        cls_records = load_jsonl(pack / "classified_reviews.jsonl")
        cls_ids = [r.get("review_id") for r in cls_records]
        dup_ids = sorted({i for i in cls_ids if cls_ids.count(i) > 1})
        hashes = [r.get("content_hash") for r in cls_records]
        dup_hashes = sorted({h for h in hashes if hashes.count(h) > 1})
        if dup_ids:
            fail(f"duplicate review_id in classified file: {len(dup_ids)}")
        if dup_hashes:
            fail(f"duplicate content_hash in classified file: {len(dup_hashes)}")

        # ---- 5. JSON Schema validation (every record) ----
        Validator = jsonschema.validators.validator_for(schema)
        Validator.check_schema(schema)
        validator = Validator(schema)
        schema_errors = []
        for i, rec in enumerate(cls_records):
            errs = list(validator.iter_errors(rec))
            if errs:
                schema_errors.append({
                    "line": i + 1,
                    "review_id": rec.get("review_id"),
                    "errors": [f"{'/'.join(str(p) for p in e.path)}: {e.message}"
                               for e in errs[:3]],
                })
        if schema_errors:
            fail(f"schema validation failed for {len(schema_errors)} record(s)")
        report["schema_validation"] = {
            "schema_id": schema.get("$id"),
            "records_validated": len(cls_records),
            "records_passed": len(cls_records) - len(schema_errors),
            "error_count": len(schema_errors),
            "first_errors": schema_errors[:5],
        }
        compact(f"schema: {len(cls_records) - len(schema_errors)}/{len(cls_records)} valid")

        # ---- 6. ID / content_hash contract vs raw + excerpt verification ----
        id_found = hash_ok = text_ok = 0
        ev_total = ev_pass = hyp_total = hyp_pass = scalar_pass = 0
        for rec in cls_records:
            rid = rec.get("review_id")
            raw = raw_by_id.get(rid)
            if raw is None:
                fail(f"review_id not present in raw export: {rid}")
                continue
            id_found += 1
            if rec.get("content_hash") == raw.get("content_hash"):
                hash_ok += 1
            else:
                fail(f"content_hash mismatch vs raw for {rid}")
            if rec.get("content_hash") == hashlib.sha256(
                    rec.get("review_text", "").encode("utf-8")).hexdigest():
                pass  # self-consistency counted below via text comparison
            else:
                fail(f"content_hash is not sha256(review_text) for {rid}")
            if rec.get("review_text") == raw.get("review_text"):
                text_ok += 1
            else:
                fail(f"review_text differs from raw for {rid}")
            raw_text = raw.get("review_text", "")
            if rec.get("evidence_excerpt") and rec["evidence_excerpt"] in raw_text:
                scalar_pass += 1
            for e in rec.get("evidence") or []:
                ev_total += 1
                if e.get("excerpt") and e["excerpt"] in raw_text:
                    ev_pass += 1
                else:
                    fail(f"evidence excerpt not found in original review: {rid}")
            for h in rec.get("hypothesis_evidence") or []:
                hyp_total += 1
                if h.get("evidence_excerpt") and h["evidence_excerpt"] in raw_text:
                    hyp_pass += 1
                else:
                    fail(f"hypothesis excerpt not found in original review: {rid}")
        report["contract_checks"] = {
            "raw_records": len(raw_records),
            "classified_records": len(cls_records),
            "review_id_found_in_raw": id_found,
            "content_hash_matches_raw": hash_ok,
            "review_text_matches_raw": text_ok,
            "sha256_text_hash_recomputed_ok": not any(
                "not sha256(review_text)" in f for f in failures),
            "raw_duplicate_review_ids": len(raw_dup_ids),
            "duplicate_review_ids_classified": len(dup_ids),
            "duplicate_content_hashes_classified": len(dup_hashes),
        }
        compact(f"contract: ids {id_found}/{len(cls_records)}, "
                f"hashes {hash_ok}/{len(cls_records)}, texts {text_ok}/{len(cls_records)}")

        # ---- 7. missing / unexpected records vs raw ----
        cls_id_set = set(cls_ids)
        missing = sorted(set(raw_by_id) - cls_id_set)
        unexpected = sorted(cls_id_set - set(raw_by_id))
        if missing:
            fail(f"missing records vs raw export: {len(missing)}")
        if unexpected:
            fail(f"classified records absent from raw export: {len(unexpected)}")
        if len(cls_id_set) != manifest.get("unique_review_ids"):
            fail(f"distinct review_id {len(cls_id_set)} != manifest "
                 f"{manifest.get('unique_review_ids')}")
        manifest_missing = manifest.get("missing_review_ids", [])
        if sorted(manifest_missing) != missing:
            fail("missing_review_ids differ from manifest contract")
        report["reconciliation"] = {
            "distinct_review_ids": len(cls_id_set),
            "expected_distinct_review_ids": manifest.get("unique_review_ids"),
            "missing_count": len(missing),
            "missing_review_ids": missing[:20],
            "unexpected_count": len(unexpected),
            "unexpected_review_ids": unexpected[:20],
            "duplicate_review_id_count": len(dup_ids),
            "duplicate_content_hash_count": len(dup_hashes),
        }

        # ---- 8. source counts vs manifest ----
        source_counts: dict[str, int] = {}
        for rec in cls_records:
            s = rec.get("source")
            source_counts[s] = source_counts.get(s, 0) + 1
        expected_sources = manifest.get("sources", {})
        if source_counts != expected_sources:
            fail(f"source counts {source_counts} != manifest {expected_sources}")
        report["reconciliation"]["source_counts"] = source_counts
        report["reconciliation"]["expected_source_counts"] = expected_sources
        compact(f"reconciliation: missing {len(missing)}, unexpected {len(unexpected)}, "
                f"dup ids {len(dup_ids)}, sources {source_counts}")

        # ---- 9. excerpt checks vs manifest expectations ----
        expected_exact = manifest.get("exact_excerpt_checks_passed")
        expected_hyp = manifest.get("hypothesis_excerpt_checks_passed")
        exact_total = ev_pass + scalar_pass
        if exact_total != expected_exact:
            fail(f"exact excerpt checks {exact_total} != manifest {expected_exact}")
        if hyp_pass != expected_hyp:
            fail(f"hypothesis excerpt checks {hyp_pass} != manifest {expected_hyp}")
        if ev_pass != ev_total or hyp_pass != hyp_total or scalar_pass != len(cls_records):
            fail("not all excerpts occur in original review text")
        report["excerpt_checks"] = {
            "evidence_in_original_review": f"{ev_pass}/{ev_total}",
            "scalar_evidence_excerpt_in_original_review":
                f"{scalar_pass}/{len(cls_records)}",
            "hypothesis_in_original_review": f"{hyp_pass}/{hyp_total}",
            "manifest_exact_excerpt_checks": expected_exact,
            "manifest_hypothesis_excerpt_checks": expected_hyp,
        }
        compact(f"excerpts: evidence {ev_pass}/{ev_total}, "
                f"scalar {scalar_pass}/{len(cls_records)}, hypothesis {hyp_pass}/{hyp_total}")

        # ---- abort before touching any database if anything failed ----
        if failures:
            raise ImportFailed(f"{len(failures)} validation failure(s); database untouched")

        # expectations for SQL re-verification, derived from the supplied contract
        expected = {
            "reviews": manifest.get("unique_review_ids"),
            "google_play": expected_sources.get("google_play"),
            "apple_app_store": expected_sources.get("apple_app_store"),
            "evidence": ev_total,
            "hypothesis": hyp_total,
        }

        # ---- 10. build DB in temp file, fully transactional ----
        args.db.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=args.db.parent, prefix=".import-", suffix=".sqlite")
        os.close(fd)
        tmp_db = Path(tmp_name)
        conn = sqlite3.connect(tmp_db)
        conn.isolation_level = None  # explicit transaction control
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in DDL:
                    conn.execute(stmt)

                for rec in cls_records:
                    cols = {}
                    for f in SCALAR_FIELDS:
                        v = rec.get(f)
                        if f in BOOL_FIELDS:
                            v = 1 if v else 0
                        cols[f] = v
                    col_names = list(cols) + [f"{f}_json" for f in JSON_ARRAY_FIELDS]
                    values = list(cols.values()) + [
                        json.dumps(rec.get(f) or [], ensure_ascii=False)
                        for f in JSON_ARRAY_FIELDS
                    ]
                    conn.execute(
                        f"INSERT INTO reviews ({', '.join(col_names)}) "
                        f"VALUES ({', '.join('?' * len(col_names))})",
                        values,
                    )
                    rid = rec["review_id"]
                    for tag in dict.fromkeys(rec.get("research_tags") or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO review_tags(review_id, tag) VALUES (?, ?)",
                            (rid, tag))
                    for cat in dict.fromkeys(rec.get("service_categories") or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO review_categories(review_id, category) VALUES (?, ?)",
                            (rid, cat))
                    for sub in dict.fromkeys(rec.get("service_subcategories") or []):
                        conn.execute(
                            "INSERT OR IGNORE INTO review_subcategories(review_id, subcategory) VALUES (?, ?)",
                            (rid, sub))
                    for i, e in enumerate(rec.get("evidence") or []):
                        conn.execute(
                            "INSERT INTO evidence(review_id, seq, excerpt, field, label, method) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (rid, i, e.get("excerpt"), e.get("field"),
                             e.get("label"), e.get("method")))
                    for i, h in enumerate(rec.get("hypothesis_evidence") or []):
                        conn.execute(
                            "INSERT INTO hypothesis_evidence(review_id, seq, hypothesis_id, "
                            "stance, evidence_excerpt, tags_json) VALUES (?, ?, ?, ?, ?, ?)",
                            (rid, i, h.get("hypothesis_id"), h.get("stance"),
                             h.get("evidence_excerpt"),
                             json.dumps(h.get("tags") or [], ensure_ascii=False)))
                # populate FTS only after all review rows exist
                conn.execute(
                    "INSERT INTO reviews_fts(review_id, review_text) "
                    "SELECT review_id, review_text FROM reviews")
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
        finally:
            conn.close()

        # ---- 11. verify temp DB before shipping it ----
        tmp_report = verify_db(tmp_db, expected)
        report["database_checks"] = tmp_report
        problems = tmp_report["problems"]
        if problems:
            raise ImportFailed(f"pre-ship verification failed: {problems}")

        # ---- 12. atomic replace: failed runs never touch the target ----
        os.replace(tmp_db, args.db)
        tmp_db = None
        final = verify_db(args.db, expected)
        report["database_checks"]["post_replace"] = {
            "review_count": final["review_count"],
            "source_counts": final["source_counts"],
            "fts_hits": final["fts_hits"],
        }
        report["database"] = {
            "path": str(args.db),
            "size_bytes": args.db.stat().st_size,
            "table_row_counts": final["table_row_counts"],
            "index_count": final["index_count"],
            "fts_table": "reviews_fts",
            "fts_query_word": final["fts_word"],
            "fts_hits": final["fts_hits"],
            "fts_sample_review_ids": final["fts_sample_ids"],
        }
        compact(f"db: {final['review_count']} reviews, "
                f"{final['table_row_counts']['review_tags']} tags, "
                f"{final['table_row_counts']['review_categories']} categories, "
                f"{final['table_row_counts']['evidence']} evidence, "
                f"{final['table_row_counts']['hypothesis_evidence']} hypothesis rows, "
                f"{final['index_count']} indexes")

        # ---- 13. FTS5 must return actual reviews ----
        if final["fts_hits"] < 1 or not final["fts_sample_ids"]:
            raise ImportFailed("FTS5 search returned no reviews")
        joined = verify_fts_join(args.db, final["fts_word"])
        if not joined:
            raise ImportFailed("FTS5 results do not join back to reviews table")
        report["database"]["fts_joined_sample"] = joined
        compact(f"fts: MATCH '{final['fts_word']}' -> {final['fts_hits']} rows; "
                f"sample ids {final['fts_sample_ids']}")

        # ---- 14. research pack must be byte-identical after the run ----
        post_hash = {p.name: sha256_file(p) for p in pack_files}
        changed = sorted(n for n in pre_hash if pre_hash[n] != post_hash.get(n))
        if changed:
            fail(f"research pack files changed during import: {changed}")
        report["research_pack_unchanged"] = {
            "files_checked": len(pre_hash),
            "changed_files": changed,
            "raw_and_classified_match_manifest": all(
                v["match"] for v in file_checks.values()),
        }
        compact(f"research pack unchanged: {len(pre_hash) - len(changed)}/{len(pre_hash)} files")

    except ImportFailed as e:
        failures.append(str(e))
    except Exception as e:  # unexpected: record, clean up, never ship partial
        failures.append(f"unexpected {type(e).__name__}: {e}")
    finally:
        if tmp_db is not None and tmp_db.exists():
            tmp_db.unlink(missing_ok=True)

    report["failures"] = failures[:20]
    report["failure_count"] = len(failures)
    report["status"] = "pass" if not failures else "fail"
    report["duration_s"] = round(time.monotonic() - t0, 2)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    compact(f"report: {args.report} ({report['status']})")
    if failures:
        for fmsg in failures[:10]:
            compact(f"FAIL: {fmsg}")
        compact(f"FAILED in {report['duration_s']}s — existing database untouched")
        return 1
    compact(f"PASS in {report['duration_s']}s -> {args.db}")
    return 0


def verify_db(db_path: Path, expected: dict) -> dict:
    """Recompute acceptance numbers in SQL from the built database.

    Expected values come from the supplied contract (manifest / validated
    record totals) — nothing is hard-coded here.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = ["reviews", "review_tags", "review_categories",
                  "review_subcategories", "evidence", "hypothesis_evidence"]
        counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in tables}
        distinct_ids = conn.execute("SELECT count(DISTINCT review_id) FROM reviews"
                                    ).fetchone()[0]
        source_counts = dict(conn.execute(
            "SELECT source, count(*) FROM reviews GROUP BY source ORDER BY source"))
        index_count = conn.execute(
            "SELECT count(*) FROM sqlite_master WHERE type='index' "
            "AND name NOT LIKE 'sqlite_%'").fetchone()[0]
        fts_row_count = conn.execute("SELECT count(*) FROM reviews_fts").fetchone()[0]
        # FTS5: pick a token from an actual review, count hits, join back
        fts_word = None
        fts_hits = 0
        sample_ids: list[str] = []
        rows = conn.execute(
            "SELECT review_text FROM reviews ORDER BY length(review_text) DESC LIMIT 5"
        ).fetchall()
        for (text,) in rows:
            words = re.findall(r"[a-z]{6,}", (text or "").lower())
            if not words:
                continue
            word = max(set(words), key=words.count)
            hits = conn.execute(
                "SELECT count(*) FROM reviews_fts WHERE reviews_fts MATCH ?",
                (word,)).fetchone()[0]
            if hits >= 1:
                fts_word, fts_hits = word, hits
                sample_ids = [r[0] for r in conn.execute(
                    "SELECT review_id FROM reviews_fts WHERE reviews_fts MATCH ? "
                    "LIMIT 3", (word,))]
                break
        problems = []
        if counts["reviews"] != expected["reviews"]:
            problems.append(f"reviews={counts['reviews']} != {expected['reviews']}")
        if distinct_ids != counts["reviews"]:
            problems.append(f"distinct ids {distinct_ids} != rows {counts['reviews']}")
        if source_counts.get("google_play") != expected["google_play"]:
            problems.append(
                f"google_play={source_counts.get('google_play')} != {expected['google_play']}")
        if source_counts.get("apple_app_store") != expected["apple_app_store"]:
            problems.append(
                f"apple_app_store={source_counts.get('apple_app_store')} != "
                f"{expected['apple_app_store']}")
        if counts["evidence"] != expected["evidence"]:
            problems.append(f"evidence rows={counts['evidence']} != {expected['evidence']}")
        if counts["hypothesis_evidence"] != expected["hypothesis"]:
            problems.append(
                f"hypothesis rows={counts['hypothesis_evidence']} != {expected['hypothesis']}")
        if fts_row_count != expected["reviews"]:
            problems.append(f"fts rows={fts_row_count} != {expected['reviews']}")
        if fts_hits < 1 or not sample_ids:
            problems.append("FTS5 returned no reviews")
        return {
            "review_count": counts["reviews"],
            "distinct_review_ids": distinct_ids,
            "source_counts": source_counts,
            "table_row_counts": counts,
            "index_count": index_count,
            "fts_row_count": fts_row_count,
            "fts_word": fts_word,
            "fts_hits": fts_hits,
            "fts_sample_ids": sample_ids,
            "problems": problems,
        }
    finally:
        conn.close()


def verify_fts_join(db_path: Path, word: str) -> list[str]:
    """FTS5 result IDs must resolve to real review rows with text."""
    if not word:
        return []
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT reviews_fts.review_id, length(reviews.review_text) "
            "FROM reviews_fts JOIN reviews ON reviews.review_id = reviews_fts.review_id "
            "WHERE reviews_fts MATCH ? LIMIT 3", (word,)).fetchall()
        return [rid for rid, ln in rows if ln and ln > 0]
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
