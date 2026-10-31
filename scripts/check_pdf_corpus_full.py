"""Read-only completion and price-row audit report for full PDF corpus.

Outputs a quality summary and deterministic review sample. No business DB edits
and no machine draft status promotion. Run in Windows PowerShell:

  python scripts/check_pdf_corpus_full.py --sample 50
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import random
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "data" / "pdf-corpus-full-completion-01" / "full-corpus-machine-01"
DB = BASE / "machine-drafts.sqlite3"


def read_rows(connection, sql, args=()):
    connection.row_factory = sqlite3.Row
    return [dict(v) for v in connection.execute(sql, args)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, default=DB, help="Existing machine-only SQLite database")
    ap.add_argument("--sample", type=int, default=50, help="Number of row-level QA samples")
    ap.add_argument("--seed", type=int, default=20261012)
    ap.add_argument("--output-dir", type=Path, default=None)
    args = ap.parse_args()
    if args.sample < 0:
        ap.error("--sample must be nonnegative")
    db = args.db.resolve()
    if not db.is_file():
        raise SystemExit(f"No existing machine database: {db}")
    output = args.output_dir.resolve() if args.output_dir else db.parent / "qa-reports"
    output.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"source_documents", "machine_page_checkpoint", "machine_row_drafts"}
        if not expected.issubset(tables):
            raise SystemExit(f"Missing tables: {sorted(expected - tables)}")
        docs = read_rows(conn, """SELECT sha,primary_source_id,source_path,page_count,source_status
                                   FROM source_documents""")
        pages = read_rows(conn, """SELECT page_key,source_sha256,source_id,page_number,status,method,
                                         review_reason,error,ocr_json,image_path,draft_count
                                  FROM machine_page_checkpoint""")
        rows = read_rows(conn, """SELECT draft_id,page_key,source_sha256,source_id,page_number,
                                        item_name,unit,quantity,unit_price,amount,
                                        arithmetic_status,review_status,evidence_json
                                 FROM machine_row_drafts""")
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    finally:
        conn.close()
    source_by_sha = {d["sha"]: d for d in docs}
    page_by_key = {p["page_key"]: p for p in pages}
    doc_counts = Counter(d["source_status"] for d in docs)
    page_counts = Counter(p["status"] for p in pages)
    methods = Counter((p["method"] or "UNKNOWN").split(":")[0] for p in pages)
    reason_counts = Counter()
    for p in pages:
        if p["error"]:
            reason_counts[str(p["error"]).split(":")[0]] += 1
        elif p["review_reason"]:
            raw = p["review_reason"]
            try:
                reasons = json.loads(raw)
                if not isinstance(reasons, list):
                    reasons = [reasons]
            except (ValueError, TypeError):
                reasons = [raw]
            for reason in reasons:
                if isinstance(reason, dict):
                    label = reason.get("reason", "ROW_LEVEL_ISSUE")
                else:
                    label = str(reason).split(":")[0]
                reason_counts[label] += 1
    sample_groups = defaultdict(list)
    for row in rows:
        p = page_by_key.get(row["page_key"]) or {}
        mode = (p.get("method") or "UNKNOWN").split(":")[0]
        sample_groups[("OCR" if mode == "OCR" else "NATIVE",
                       row["review_status"], row["arithmetic_status"])].append(row)
    rng = random.Random(args.seed)
    for group in sample_groups.values():
        rng.shuffle(group)
    keys = sorted(sample_groups)
    selected = []
    while len(selected) < min(args.sample, len(rows)):
        keys = [k for k in keys if sample_groups[k]]
        if not keys:
            break
        for key in keys:
            if len(selected) >= min(args.sample, len(rows)):
                break
            selected.append(sample_groups[key].pop())
    review = []
    for i, r in enumerate(selected, 1):
        p = page_by_key.get(r["page_key"]) or {}
        doc = source_by_sha.get(r["source_sha256"]) or {}
        source_file = (ROOT / doc.get("source_path", "")).resolve() if doc else None
        evidence = json.loads(r["evidence_json"])
        review.append({
            "sample_id": f"QA-{i:03d}",
            "source_id": r["source_id"],
            "source_pdf": str(source_file) if source_file else "",
            "page_1_based": r["page_number"],
            "method": p.get("method", ""),
            "item_name": r["item_name"],
            "unit": r["unit"],
            "quantity": r["quantity"],
            "unit_price": r["unit_price"],
            "amount": r["amount"],
            "arithmetic_status": r["arithmetic_status"],
            "machine_review_status": r["review_status"],
            "ocr_image": p.get("image_path") or "",
            "ocr_json": p.get("ocr_json") or "",
            "source_cell_or_box": json.dumps({
                "row_index": evidence.get("row_index"),
                "row_bbox": evidence.get("row_bbox"),
                "table_bbox": evidence.get("table_bbox"),
                "row_tokens": evidence.get("row_tokens"),
                "column_binding": evidence.get("column_binding"),
                "context": evidence.get("context"),
                "issues": evidence.get("issues")
            }, ensure_ascii=False),
            "human_check_item_and_spec": "",
            "human_check_unit_and_quantity": "",
            "human_check_price_and_amount": "",
            "human_check_vendor_and_stage": "",
            "human_review_decision": "",
            "human_comments": ""
        })
    # Reviewer should see every page with no reliable table, not just OCR exceptions.
    with (output / "page-review-queue.csv").open("w", newline="", encoding="utf-8-sig") as out:
        names=("source_id", "source_pdf", "page_number", "status", "method", "review_reason", "error", "image_path", "ocr_json")
        writer=csv.DictWriter(out,fieldnames=names)
        writer.writeheader()
        for p in pages:
            if p["status"] not in ("REVIEW_REQUIRED","ERROR"):
                continue
            doc=source_by_sha.get(p["source_sha256"]) or {}
            original=(ROOT / doc["source_path"]).resolve() if doc.get("source_path") else ""
            writer.writerow({"source_id":p["source_id"],"source_pdf":str(original),
                             "page_number":p["page_number"],"status":p["status"],
                             "method":p.get("method"),"review_reason":p.get("review_reason"),
                             "error":p.get("error"),"image_path":p.get("image_path"),
                             "ocr_json":p.get("ocr_json")})
    if review:
        with (output / "price-row-sample.csv").open("w", newline="", encoding="utf-8-sig") as out:
            writer = csv.DictWriter(out, fieldnames=review[0].keys())
            writer.writeheader()
            writer.writerows(review)
    with (output / "processing-errors.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, fieldnames=("source_id","page_number","status","method","error","review_reason"))
        writer.writeheader()
        for p in pages:
            if p["status"] == "ERROR":
                writer.writerow({key: p.get(key, "") for key in writer.fieldnames})
    total_pages=sum(int(d["page_count"]) for d in docs)
    terminal_statuses={"STRUCTURED","REVIEW_REQUIRED","NO_TEXT"}
    completed=sum(page_counts[s] for s in terminal_statuses)
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "full_manifest_documents": len(docs),
        "full_manifest_pages": total_pages,
        "complete_page_attempts": completed,
        "remaining_page_attempts": total_pages-completed,
        "documents_by_status": dict(doc_counts),
        "pages_by_status": dict(page_counts),
        "pages_by_method_family": dict(methods),
        "machine_draft_rows": len(rows),
        "draft_rows_by_review_status": dict(Counter(r["review_status"] for r in rows)),
        "draft_rows_by_arithmetic_status": dict(Counter(r["arithmetic_status"] for r in rows)),
        "reason_counts_top20": dict(reason_counts.most_common(20)),
        "sample_requested": args.sample,
        "sample_generated": len(review),
        "sample_distinct_sources": len({r["source_id"] for r in review}),
        "sample_is_human_verified": False,
        "error_pages": page_counts["ERROR"],
        "database_integrity": integrity,
        "foreign_key_errors": fk,
        "machine_data_are_not_approved_prices": True,
        "ready_for_business_price_release": False
    }
    (output / "quality-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nREPORT_DIRECTORY={output}")
    print("Review original PDF pages and fill price-row-sample.csv before approving any price.")
    return summary


if __name__ == "__main__":
    main()
