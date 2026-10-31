"""Recovery protections for machine-only PDF OCR on intermittent power-on windows.

All work is isolated under BASE. Never modifies source PDF, frozen parser,
blind-test score, candidate-price registry, or any price approval flag.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from run_pdf_corpus_full import sources, quote_priority

ACCESS_VIOLATION = 0xC0000005
MAX_SNAPSHOTS = 3


def utc():
    return datetime.now(timezone.utc).isoformat()


def safe_sqlite_snapshot(db: Path, backup_dir: Path, *, keep=MAX_SNAPSHOTS):
    """SQLite online backup; atomic rename only after integrity/FK validation.

    Backup is separate from source database and remains local to the same drive.
    Failed snapshot is never published or substituted for the live DB.
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro",
                                      uri=True, timeout=45)) as src:
        src.execute("pragma busy_timeout=45000")
        count = src.execute(
            "select count(*) from machine_page_checkpoint").fetchone()[0]
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        stem = f"machine-{count:05d}-{timestamp}"
        temp = backup_dir / (stem + ".sqlite3.tmp")
        final = backup_dir / (stem + ".sqlite3")
        try:
            with closing(sqlite3.connect(temp)) as dst:
                src.backup(dst, pages=100, sleep=0.1)
                integrity = dst.execute("pragma integrity_check").fetchone()[0]
                fk = len(dst.execute("pragma foreign_key_check").fetchall())
                if integrity != "ok" or fk:
                    raise RuntimeError(f"Snapshot failed validation: {integrity}, fk={fk}")
                if dst.execute(
                    "select count(*) from machine_page_checkpoint").fetchone()[0] < count:
                    raise RuntimeError("Snapshot page count regressed unexpectedly")
            with temp.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            os.replace(temp, final)
            meta = dict(created_utc=utc(), path=str(final), file_sha256=digest,
                        checkpoint_rows=count, integrity="ok", foreign_key_errors=0,
                        not_a_formal_price_backup=True)
            marker = final.with_suffix(".json")
            marker.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                              encoding="utf8")
        finally:
            if temp.exists():
                temp.unlink()
    snapshots = sorted(backup_dir.glob("machine-*.sqlite3"))
    for old in snapshots[:-keep]:
        old.unlink()
        marker = old.with_suffix(".json")
        if marker.exists():
            marker.unlink()
    return meta


def first_unattempted_page(db: Path):
    """Return identity of next page the stock --priority price-first runner selects.

    ERROR checkpoints are skipped by run_pdf_corpus_full.py when --retry-errors
    is NOT given. Terminal checkpoint pages are also skipped by --resume.
    """
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro",
                                      uri=True, timeout=20)) as conn:
        already = {r[0] for r in conn.execute(
            "select page_key from machine_page_checkpoint")}
    for src in sorted(sources().values(), key=quote_priority):
        for page in range(1, src["count"]+1):
            key = f"{src['sha']}:{page}"
            if key not in already:
                return dict(page_key=key, source_sha256=src["sha"],
                            source_id=src["id"], page_number=page,
                            source_path=src["rel"])
    return None


def read_crash_history(path: Path):
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(data, list):
        raise RuntimeError("Invalid crash history format")
    return data


def append_crash_event(path: Path, page: dict | None, returncode: int,
                       batch: int, done_pages: int):
    records = read_crash_history(path)
    event = dict(time_utc=utc(), returncode=returncode & 0xFFFFFFFF,
                 batch=batch, done_pages=done_pages,
                 next_page=page, quarantined=False)
    records.append(event)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(records, ensure_ascii=False, indent=2),
                    encoding="utf8")
    os.replace(temp, path)
    identical = [r for r in records
                 if r.get("returncode") == ACCESS_VIOLATION
                 and page is not None
                 and (r.get("next_page") or {}).get("page_key") == page["page_key"]]
    return event, len(identical)


def quarantine_repeated_crash(db: Path, page: dict, *,
                              attempts: int, returncode: int):
    """Explicitly record one source page as ERROR, not a successful OCR page.

    The caller MUST verify repeated access violations at the same next-page key.
    This is an audit queue, not data loss or price approval.
    """
    if attempts < 2 or (returncode & 0xFFFFFFFF) != ACCESS_VIOLATION:
        raise ValueError("Quarantine requires >=2 access violations on same page")
    conn = sqlite3.connect(db, timeout=30)
    try:
        conn.execute("pragma foreign_keys=on")
        existing = conn.execute(
            "select status from machine_page_checkpoint where page_key=?",
            (page["page_key"],)).fetchone()
        if existing:
            raise RuntimeError("Page has a checkpoint; refusing to overwrite")
        actual = conn.execute(
            "select primary_source_id,source_path,page_count from source_documents where sha=?",
            (page["source_sha256"],)).fetchone()
        if not actual or actual[0] != page["source_id"] or actual[1] != page["source_path"]:
            raise RuntimeError("Source identity mismatch; refusing quarantine")
        if not 1 <= page["page_number"] <= actual[2]:
            raise RuntimeError("Invalid page number")
        if conn.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("Database corrupted; refuse quarantine")
        with conn:
            conn.execute("""insert into machine_page_checkpoint(
                page_key,source_sha256,source_id,page_number,status,method,
                draft_count,review_reason,error,attempts,elapsed_ms,updated_at)
                values(?,?,?,?,?,?,?,?,?,?,?,current_timestamp)""",
                (page["page_key"], page["source_sha256"], page["source_id"],
                 page["page_number"], "ERROR", "OCR:CRASH_QUARANTINE", 0,
                 "OCR_CHILD_REPEATED_ACCESS_VIOLATION_NEEDS_REVIEW",
                 "Repeated child access violations; no machine rows recovered",
                 attempts, 0))
        assert conn.execute("pragma integrity_check").fetchone()[0] == "ok"
        assert not conn.execute("pragma foreign_key_check").fetchall()
        return dict(quarantined_page=page, status="ERROR",
                    attempts=attempts, manual_review_required=True)
    finally:
        conn.close()
