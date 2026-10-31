"""Build a read-only, source-level checkpoint for PDF corpus recovery.

This does not parse PDFs, OCR pages, or write any candidate database. It reconciles
the complete source manifest with the current isolated recovery database and the
existing page/evidence queues so continuation can resume without double counting.
"""
from __future__ import annotations

import csv
import hashlib
import json
import pathlib
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone

ROOT = pathlib.Path(r"F:\程序\database")
MAT = pathlib.Path(r"F:\程序\database-materials")
OUT = ROOT / "data" / "pdf-corpus-full-completion-01"
MANIFEST = MAT / "bulk-pdf-full-run-01" / "source-manifest.csv"
DOCS = MAT / "bulk-pdf-full-run-01" / "document-results.csv"
QUEUE = MAT / "bulk-pdf-extract-02" / "next-pages-queue.csv"
PAGE_MANIFEST = ROOT / "data" / "pdf-vision-value-recovery-04" / "page-manifest.json"
DB = ROOT / "data" / "pdf-recovery-productive-01" / "cost-candidates-recovery-productive-copy.sqlite3"
FROZEN_DB = MAT / "bulk-pdf-extract-02" / "cost-candidates.sqlite3"


def sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def read_csv(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))


def main() -> None:
    manifest = read_csv(MANIFEST)
    docs = {r["source_id"]: r for r in read_csv(DOCS)}
    queue = read_csv(QUEUE)
    page_manifest = json.loads(PAGE_MANIFEST.read_text(encoding="utf-8"))
    queue_by_source: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in queue:
        queue_by_source[row["source_id"]].append(row)
    evidence_by_source: dict[str, list[dict]] = defaultdict(list)
    for row in page_manifest:
        evidence_by_source[row["source_id"]].append(row)

    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    candidate_counts = Counter(r[0] for r in con.execute("select source_id from recovered_candidates"))
    candidate_total = con.execute("select count(*) from recovered_candidates").fetchone()[0]
    source_table_count = con.execute("select count(*) from recovery_sources").fetchone()[0]
    statuses = dict(con.execute("select review_status,count(*) from recovered_candidates group by review_status"))
    integrity = con.execute("pragma integrity_check").fetchone()[0]
    fk = len(con.execute("pragma foreign_key_check").fetchall())
    con.close()

    rows = []
    for m in manifest:
        sid = m["source_id"]
        doc = docs.get(sid, {})
        q = queue_by_source.get(sid, [])
        ev = evidence_by_source.get(sid, [])
        outcome = m["outcome"]
        if candidate_counts[sid]:
            state = "CANDIDATES_IN_ISOLATED_DB"
        elif q:
            state = "PAGE_QUEUE_NOT_VISUALLY_VERIFIED"
        elif outcome == "SCAN_OR_NO_TEXT_LAYER":
            state = "SCAN_OR_NO_TEXT_LAYER_REVIEW_REQUIRED"
        elif outcome == "PARTIAL_REVIEW_REQUIRED":
            state = "PARTIAL_REVIEW_REQUIRED"
        elif outcome == "UNSUPPORTED_OR_ERROR":
            state = "UNSUPPORTED_OR_ERROR"
        elif outcome == "NO_COST_TABLE_SIGNAL":
            state = "NO_COST_TABLE_SIGNAL"
        else:
            state = outcome
        rows.append({
            "source_id": sid,
            "source_sha256": m["source_sha256"],
            "source_path": m["source_path"],
            "page_count": doc.get("page_count", ""),
            "document_role": m.get("document_role", ""),
            "manifest_outcome": outcome,
            "checkpoint_state": state,
            "existing_candidate_count": candidate_counts[sid],
            "queued_page_count": len(q),
            "existing_evidence_page_count": len(ev),
            "review_status": doc.get("review_status", ""),
        })

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "source-checkpoint.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)

    counter = Counter(r["checkpoint_state"] for r in rows)
    report = {
        "checkpoint": "PDF-CORPUS-FULL-COMPLETION-01",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "manifest_occurrences": len(manifest),
        "manifest_unique_sha": len({r["source_sha256"] for r in manifest}),
        "classified_unique_sources": len(rows),
        "checkpoint_state_counts": dict(counter),
        "queued_pages": len(queue),
        "queued_page_priorities": dict(Counter(r["priority"] for r in queue)),
        "existing_isolated_db": {
            "path": str(DB), "sha256": sha256(DB), "candidate_count": candidate_total,
            "source_count": source_table_count, "candidate_source_count": len(candidate_counts), "review_statuses": statuses,
            "integrity_check": integrity, "foreign_key_violations": fk,
        },
        "frozen_db_sha256": sha256(FROZEN_DB),
        "completion_status": "CONTINUATION_REQUIRED",
        "blocked_reason": (
            "All 1349 unique sources have file-level classifications, but reliable completion "
            "still requires original-page visual verification for queued and scan sources. "
            "No new candidates were written in this checkpoint."
        ),
        "remaining_work": {
            "queued_pages_without_visual_verification": len(queue),
            "scan_or_no_text_sources": counter["SCAN_OR_NO_TEXT_LAYER_REVIEW_REQUIRED"],
            "isolated_db_sources_with_candidates": len(candidate_counts),
            "isolated_db_source_table_count": source_table_count,
            "reliable_new_candidate_writes_this_run": 0,
            "ocr_calls": 0,
            "formal_business_writes": 0,
            "human_confirmed": 0,
        },
    }
    (OUT / "checkpoint.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "FULL-COMPLETION-CHECKPOINT.md").write_text(
        "# PDF-CORPUS-FULL-COMPLETION-01 检查点\n\n"
        "状态：`CONTINUATION_REQUIRED`\n\n"
        f"- 全量台账：{len(manifest)} 次出现，{len({r['source_sha256'] for r in manifest})} 个唯一 SHA。\n"
        f"- 隔离恢复库：{candidate_total} 条，{len(candidate_counts)} 个来源；完整性 `{integrity}`，外键违规 `{fk}`。\n"
        f"- 预筛选页队列：{len(queue)} 页；尚未完成原图视觉核验。\n"
        f"- 扫描/无文本来源：{counter['SCAN_OR_NO_TEXT_LAYER_REVIEW_REQUIRED']} 个；本检查点未启动 OCR。\n\n"
        "全量文件级分类已重新对账，但可靠造价候选的全量恢复尚未完成。该检查点不新增候选、不修改冻结库或正式业务数据库。\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
