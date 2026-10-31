"""Resumable, idempotent machine-only PDF row draft producer.

This runner never promotes machine output to a trusted candidate. It writes only
MACHINE_DRAFT/PENDING_VISUAL rows into an isolated SQLite database and records
one durable page checkpoint per source SHA/page.
"""
from __future__ import annotations
import argparse, csv, hashlib, json, shutil, sqlite3, time
from pathlib import Path
from pdf_field_binding import records_for_table

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "pdf-corpus-full-completion-01"
MATERIALS = Path(r"F:\程序\database-materials")
QUEUE = MATERIALS / "bulk-pdf-extract-02" / "next-pages-queue.csv"
PROTECTED_BATCH = DATA / "batch-runner-100-01"
OUT = DATA / "field-binding-qa-01" / "machine-preview"
BASE = ROOT / "data" / "pdf-corpus-full-completion-01" / "execute-batch-01" / "cost-candidates-full-work.sqlite3"

def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""): h.update(b)
    return h.hexdigest()

def load_queue():
    with QUEUE.open(encoding="utf-8-sig", errors="replace", newline="") as f:
        return list(csv.DictReader(f))

def pdf_path(rel: str) -> Path:
    # Manifest paths are relative to the project input root, not the materials
    # queue root. Keep resolution deterministic and confined to ROOT.
    p = (ROOT / rel).resolve()
    try:
        p.relative_to(ROOT.resolve())
    except ValueError:
        return ROOT / "__invalid_source_path__"
    # The verified UTF-8 manifest path is authoritative; no fuzzy source lookup.
    return p

def native_page(path: Path, page_no: int):
    try:
        import fitz
        with fitz.open(path) as doc:
            if page_no < 1 or page_no > len(doc): return None, "PAGE_OUT_OF_RANGE"
            return doc[page_no - 1].get_text("dict"), None
    except Exception as e:
        return None, f"PDF_READ_ERROR:{type(e).__name__}"

def text_lines(d):
    if not d: return []
    out=[]
    for b in d.get("blocks", []):
        for line in b.get("lines", []):
            spans=line.get("spans", []); txt="".join(s.get("text","") for s in spans).strip()
            if txt: out.append((txt, line.get("bbox")))
    return out

def table_rows(path: Path, page_no: int):
    """Parse rows only when real table headers bind the numeric columns."""
    import fitz
    with fitz.open(path) as doc:
        tabs = doc[page_no - 1].find_tables()
        output = []
        for ti, table in enumerate(tabs.tables):
            row_bboxes = [list(x.bbox) for x in table.rows]
            records, ignored = records_for_table(
                table.extract(), table_index=ti, bbox=list(table.bbox),
                row_bboxes=row_bboxes,
            )
            output.extend(records)
        return output

def init_db(path: Path):
    if not path.exists(): shutil.copy2(BASE, path)
    c=sqlite3.connect(path); c.execute("""create table if not exists machine_page_checkpoint(
      page_key text primary key, source_id text, source_sha256 text, page_number integer,
      source_path text, status text, row_count integer, draft_count integer,
      review_count integer, error text, elapsed_ms integer, attempt_count integer,
      updated_at text)""")
    c.execute("""create table if not exists machine_row_drafts(
      draft_id text primary key, page_key text, source_id text, source_sha256 text,
      page_number integer, row_index integer, item_name text, project_feature text,
      unit text, quantity text, unit_price text, amount text, arithmetic_status text,
      draft_status text, dedup_status text, source_json text not null)""")
    c.commit(); return c

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-pages", type=int, default=100)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--output-dir", type=Path, default=OUT,
                    help="Separate output path for a new QA run; original batch database stays intact")
    ap.add_argument("--only-source", action="append", default=[],
                    help="Optional source ID filter, for QA tests (repeatable)")
    args = ap.parse_args()
    outdir = args.output_dir.resolve()
    if outdir == PROTECTED_BATCH.resolve():
        raise SystemExit("Original 394-row batch database is read-only during field QA")
    outdir.mkdir(parents=True, exist_ok=True)
    dbp = outdir / "drafts.sqlite3"
    if args.reset and dbp.exists():
        dbp.unlink()
    c = init_db(dbp)
    c.row_factory = sqlite3.Row
    done = {f"{r['source_sha256']}:{r['page_number']}"
            for r in c.execute("select source_sha256,page_number from machine_page_checkpoint where status in ('PROCESSED','NO_COST_SIGNAL','REVIEW_REQUIRED','NO_TEXT')")
            if r["source_sha256"]}
    queue = load_queue()
    selected = []
    used = set()
    for q in queue:
        if args.only_source and q.get("source_id") not in args.only_source:
            continue
        p = pdf_path(q.get("source_path", ""))
        source_sha = q.get("source_sha256") or (sha256(p) if p.exists() else "")
        key = f"{source_sha}:{q.get('page_number')}"
        if key in used or (args.resume and key in done):
            continue
        used.add(key)
        selected.append((key, dict(q, _resolved_sha=source_sha)))
        if len(selected) >= args.max_pages:
            break
    metrics = dict(requested_pages=args.max_pages, selected_pages=0, processed_pages=0,
                   skipped_existing=len(done), draft_rows=0, arithmetic_pass=0,
                   review_rows=0, no_text_pages=0, errors=0,
                   started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    started = time.monotonic()
    for key, q in selected:
        t0 = time.monotonic()
        sid = q.get("source_id", "")
        page_no = int(q.get("page_number") or 0)
        rel = q.get("source_path", "")
        p = pdf_path(rel)
        source_sha = q.get("_resolved_sha") or ""
        error = None
        rows = []
        if not p.is_file():
            error = "SOURCE_NOT_FOUND"
            status = "ERROR"
        else:
            source, error = native_page(p, page_no)
            if error:
                status = "ERROR"
            else:
                try:
                    rows = table_rows(p, page_no)
                    status = ("PROCESSED" if rows else
                              "NO_TEXT" if not text_lines(source) else "REVIEW_REQUIRED")
                except Exception as exc:
                    error = f"TABLE_PARSE_ERROR:{type(exc).__name__}:{str(exc)[:200]}"
                    status = "REVIEW_REQUIRED"
        # Re-run of the same page replaces only the matching new QA draft rows;
        # old archival database is never the destination for QA runs.
        c.execute("delete from machine_row_drafts where page_key=?", (key,))
        reviews = 0
        for record in rows:
            ri = record["row_index"]
            group = record["group_index"]
            info = record["evidence"]
            ti = info["table_index"]
            draft_id = f"{source_sha[:16]}-p{page_no:04d}-t{ti:03d}-r{ri:04d}-g{group:03d}"
            info.update(source_page=page_no, source_sha256=source_sha,
                        source_path=rel, draft_id=draft_id, visual_verified=False,
                        field_binding_verified=False)
            binding = record["binding_status"]
            reviews += binding == "REVIEW_REQUIRED"
            metrics["arithmetic_pass"] += record["arithmetic_status"] == "PASS"
            c.execute("""insert into machine_row_drafts
               (draft_id,page_key,source_id,source_sha256,page_number,row_index,
                item_name,project_feature,unit,quantity,unit_price,amount,
                arithmetic_status,draft_status,dedup_status,source_json)
               values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (draft_id,key,sid,source_sha,page_no,ri,record["item_name"],
                 record["project_feature"],record["unit"],record["quantity"],
                 record["unit_price"],record["amount"],
                 record["arithmetic_status"],"MACHINE_DRAFT",binding,
                 json.dumps(info,ensure_ascii=False)))
        old = c.execute("select attempt_count from machine_page_checkpoint where page_key=?",(key,)).fetchone()
        c.execute("""insert or replace into machine_page_checkpoint values
          (?,?,?,?,?,?,?,?,?,?,?, ?,datetime('now'))""",
          (key,sid,source_sha,page_no,rel,status,len(rows),len(rows),reviews,
           error,round((time.monotonic()-t0)*1000),(old["attempt_count"]+1 if old else 1)))
        c.commit()
        metrics["selected_pages"] += 1
        metrics["processed_pages"] += 1 if status != "ERROR" else 0
        metrics["draft_rows"] += len(rows)
        metrics["review_rows"] += reviews
        metrics["no_text_pages"] += status == "NO_TEXT"
        metrics["errors"] += status == "ERROR"
    metrics["elapsed_seconds"] = round(time.monotonic()-started,3)
    metrics["throughput_pages_per_sec"] = round(metrics["processed_pages"]/max(.001,metrics["elapsed_seconds"]),3)
    metrics["db_integrity"] = c.execute("pragma integrity_check").fetchone()[0]
    metrics["foreign_key_violations"] = len(c.execute("pragma foreign_key_check").fetchall())
    metrics["checkpoint_cursor"] = c.execute(
        "select page_key from machine_page_checkpoint order by rowid desc limit 1").fetchone()
    metrics["checkpoint_cursor"] = (metrics["checkpoint_cursor"][0] if metrics["checkpoint_cursor"] else None)
    metrics["status"] = "PASS_MACHINE_DRAFT_ONLY" if metrics["errors"] == 0 else "PARTIAL"
    c.close()
    (outdir / "metrics.json").write_text(json.dumps(metrics,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(metrics,ensure_ascii=False,indent=2))

if __name__ == "__main__":
    main()
