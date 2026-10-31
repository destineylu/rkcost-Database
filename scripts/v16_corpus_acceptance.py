"""V16 whole-corpus quality ledger. Fully machine-side; no price approval.

The ledger is separate from all original machine/OCR/V9/Registry databases.
Creates 1,349 source dossiers and 14,265 page gates, merges frozen prior
evidence, and classifies *machine* checks separately from source-truth
certification. Invoke:
    python scripts/v16_corpus_acceptance.py init
    python scripts/v16_corpus_acceptance.py status
    python scripts/v16_corpus_acceptance.py export
This is a conservative acceptance *workflow*, never an accuracy claim.
"""
from __future__ import annotations
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import argparse,csv,json,sqlite3,os,hashlib

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
MACHINE=BASE/"machine-drafts.sqlite3"
QA=BASE/"quality-precision-20261019"
OUT=BASE/"v16-full-source-acceptance"
OUT.mkdir(parents=True,exist_ok=True)
DATABASE=OUT/"v16-all-1349-source-ledger.sqlite3"
RISK=QA/"V13-FULL-14265-SOURCE-PAGE-QC-RISK-REGISTER.csv"
OLDDET=QA/"v14-independent-page-layout-1501/v14-independent-detector-1501.sqlite3"
ISSUES=QA/"v14-zero-draft-1501-geometry/v14-novel-price-triples-awaiting-second-ocr.csv"
HELD=QA/"V13-237-UNRESOLVED-DUAL-OCR-SOURCE-REVIEW.csv"
NEW=QA/"v14-independent-page-layout-1501/v14-independent-v6-detected-new-priced-row-hypotheses.csv"
CONFLICT=QA/"v14-zero-draft-1501-geometry/v14-17-dual-OCR-numeric-disagreements.csv"
def utc():return datetime.now(timezone.utc).isoformat()
def ro(path):
    return sqlite3.connect("file:"+Path(path).resolve().as_posix()+"?mode=ro",uri=True)
def rows(path):
    if not path.is_file():return []
    with path.open("r",encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def sql(db):
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("""CREATE TABLE IF NOT EXISTS sources(
       sha TEXT PRIMARY KEY, source_id TEXT NOT NULL,source_file TEXT NOT NULL,
       page_count INTEGER NOT NULL, file_exists INTEGER NOT NULL,
       machine_pages INTEGER NOT NULL,machine_rows INTEGER NOT NULL,
       machine_error_pages INTEGER NOT NULL, checked_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS pages(
       page_key TEXT PRIMARY KEY,source_sha TEXT NOT NULL,source_id TEXT NOT NULL,
       page INTEGER NOT NULL,ocr_status TEXT NOT NULL,ocr_method TEXT NOT NULL,
       original_drafts INTEGER NOT NULL, original_raster TEXT NOT NULL,
       original_raster_sha TEXT NOT NULL,original_ocr_json TEXT NOT NULL,
       risk TEXT NOT NULL,machine_issue_reason TEXT NOT NULL,
       machine_row_field_errors INTEGER NOT NULL,
       machine_row_amount_flags INTEGER NOT NULL,
       price_line_hypotheses INTEGER NOT NULL,
       unresolved_source_rows INTEGER NOT NULL,
       independent_det_status TEXT NOT NULL DEFAULT 'PENDING',
       independent_region_count INTEGER NOT NULL DEFAULT 0,
       independent_unmatched_count INTEGER NOT NULL DEFAULT 0,
       independent_detection_evidence_file TEXT NOT NULL DEFAULT '',
       independent_image_origin TEXT NOT NULL DEFAULT '',
       independent_raster_sha TEXT NOT NULL DEFAULT '',
       independent_checked_at TEXT NOT NULL DEFAULT '',
       independent_attempts INTEGER NOT NULL DEFAULT 0,
       error_message TEXT NOT NULL DEFAULT '',
       source_truth_status TEXT NOT NULL DEFAULT 'NOT_ESTABLISHED',
       final_technical_status TEXT NOT NULL DEFAULT 'NOT_SOURCE_CERTIFIED',
       UNIQUE(source_sha,page)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS source_provenance_checks(
       source_sha TEXT PRIMARY KEY,verified_file_bytes INTEGER NOT NULL,
       verified_mtime_ns INTEGER NOT NULL,verified_utc TEXT NOT NULL,
       source_pdf_sha256_valid INTEGER NOT NULL
    )""")
    fields={r[1] for r in db.execute("PRAGMA table_info(pages)")}
    if "independent_rec_status" not in fields:
        db.execute("ALTER TABLE pages ADD COLUMN independent_rec_status TEXT NOT NULL DEFAULT 'PENDING'")
    if "independent_recognized_count" not in fields:
        db.execute("ALTER TABLE pages ADD COLUMN independent_recognized_count INTEGER NOT NULL DEFAULT 0")
    if "independent_rec_checked_at" not in fields:
        db.execute("ALTER TABLE pages ADD COLUMN independent_rec_checked_at TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE TABLE IF NOT EXISTS independent_recognized_regions(
       page_key TEXT NOT NULL,region_index INTEGER NOT NULL,
       source_sha TEXT NOT NULL,bbox_json TEXT NOT NULL,
       detector_score REAL NOT NULL,ocrv6_text TEXT NOT NULL,
       ocrv6_score REAL NOT NULL,field_class TEXT NOT NULL,
       original_image_sha TEXT NOT NULL,completed_utc TEXT NOT NULL,
       PRIMARY KEY(page_key,region_index)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_pages_priority ON pages(independent_det_status,risk,page_key)")
    db.execute("CREATE INDEX IF NOT EXISTS ix_pages_source ON pages(source_sha,page)")
    db.commit()
def filehash(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""):h.update(chunk)
    return h.hexdigest()
def count_issues():
    held=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in rows(HELD))
    new=Counter((r["source_sha256"],int(r["page"])) for r in rows(NEW))
    conflicts=Counter((r["original_PDF_sha256"],int(r["source_pdf_page"])) for r in rows(CONFLICT))
    novel=Counter((r["source_sha256"],int(r["source_pdf_page"])) for r in rows(ISSUES))
    return held,new,conflicts,novel
def qc(riskrow,cp,fields,numeric,held,new,conflicts,novel):
    sha,page=cp["source_sha256"],cp["page_number"];k=(sha,page)
    reason=[]
    if cp["status"]=="ERROR":reason.append("OCR_FAILURE_NOT_REVIEWED")
    if fields:reason.append("MISSING_OR_AMBIGUOUS_MACHINE_FIELDS")
    if numeric:reason.append("MACHINE_AMOUNT_OR_ARITHMETIC_EXCEPTION")
    if held[k]:reason.append("V13_HELD_MACHINE_CANDIDATES")
    if new[k]:reason.append("V14_NEW_POTENTIAL_PRINTED_PRICE_ROWS")
    if conflicts[k]:reason.append("DUAL_OCR_NUMERIC_DISAGREEMENT")
    if cp["draft_count"]==0 and novel[k]:reason.append("ZERO_DRAFT_NEW_LINE_EVIDENCE")
    if cp["draft_count"]==0 and riskrow["risk_tier"] in ("P0","P1"):
        reason.append("ZERO_DRAFT_HIGH_RISK_PAGE")
    if riskrow["risk_tier"]=="P3":
        reason.append("P3_NOT_PROVEN_NONPRICE")
    return ";".join(reason)
def init():
    if not MACHINE.exists():raise RuntimeError("Full corpus machine checkpoint missing")
    risk={r["page_key"]:r for r in rows(RISK)}
    if len(risk)!=14265:raise ValueError("Frozen 14,265-page risk register missing or changed")
    held,new,conflicts,novel=count_issues()
    with closing(ro(MACHINE)) as old:
        old.row_factory=sqlite3.Row
        originals=[dict(r) for r in old.execute("SELECT sha,primary_source_id,source_path,page_count FROM source_documents")]
        checkpoint=[dict(r) for r in old.execute("""SELECT page_key,source_sha256,source_id,page_number,
                 status,method,draft_count,image_path,image_sha256,ocr_json
                 FROM machine_page_checkpoint""")]
        bypage=defaultdict(list)
        for r in old.execute("""SELECT page_key,item_name,unit,quantity,unit_price,
                   amount,arithmetic_status FROM machine_row_drafts"""):
            bypage[r["page_key"]].append(tuple(r)[1:])
    if len(originals)!=1349 or len(checkpoint)!=14265 or sum(x["page_count"] for x in originals)!=14265:
        raise ValueError("Frozen source population unexpected")
    for cp in checkpoint:
        if cp["page_key"] not in risk or len(bypage[cp["page_key"]])!=cp["draft_count"]:
            raise ValueError("Machine row checkpoint inconsistent")
    docs={x["sha"]:x for x in originals}
    sourcecounts=Counter(x["source_sha256"] for x in checkpoint)
    draftcounts=Counter()
    errors=Counter()
    rec=[]
    for cp in checkpoint:
        sid=cp["source_sha256"]
        draftcounts[sid]+=cp["draft_count"]
        errors[sid]+=int(cp["status"]=="ERROR")
        field_errors=0;amount_flags=0
        for name,unit,q,p,a,astat in bypage[cp["page_key"]]:
            if not all(str(x or "").strip() for x in (name,unit,q,p,a)):field_errors+=1
            if str(astat or "").upper() not in ("OK","PASS","EXACT","ROUNDING_OK","ROUNDING_MATCH","ARITHMETIC_OK"):
                # Original flags need independent check; do not assume any label defines truth.
                amount_flags+=1
        r=risk[cp["page_key"]]
        signals=qc(r,cp,field_errors,amount_flags,held,new,conflicts,novel)
        rec.append((cp["page_key"],sid,cp["source_id"],cp["page_number"],cp["status"],
             cp["method"] or "",cp["draft_count"],cp["image_path"] or "",cp["image_sha256"] or "",
             cp["ocr_json"] or "",r["risk_tier"],signals,field_errors,amount_flags,
             novel[(sid,cp["page_number"])]+new[(sid,cp["page_number"])],
             held[(sid,cp["page_number"])]))
    with closing(sqlite3.connect(DATABASE)) as db:
        sql(db);db.execute("BEGIN IMMEDIATE")
        try:
            known=db.execute("SELECT count(*) FROM pages").fetchone()[0]
            if known not in (0,14265):raise ValueError("Partial source ledger corruption; stop")
            if not known:
                db.executemany("""INSERT INTO pages
                  (page_key,source_sha,source_id,page,ocr_status,ocr_method,original_drafts,
                   original_raster,original_raster_sha,original_ocr_json,risk,machine_issue_reason,
                   machine_row_field_errors,machine_row_amount_flags,price_line_hypotheses,
                   unresolved_source_rows) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",rec)
            for doc in originals:
                db.execute("""INSERT INTO sources VALUES(?,?,?,?,?,?,?, ?,?)
                  ON CONFLICT(sha) DO UPDATE SET file_exists=excluded.file_exists,
                  checked_at=excluded.checked_at""",
                  (doc["sha"],doc["primary_source_id"],doc["source_path"],doc["page_count"],
                   int(Path(doc["source_path"]).is_file()),sourcecounts[doc["sha"]],
                   draftcounts[doc["sha"]],errors[doc["sha"]],utc()))
                if sourcecounts[doc["sha"]]!=doc["page_count"]:
                    raise ValueError("Source original page count mismatch: "+doc["primary_source_id"])
            db.commit()
        except Exception:
            db.rollback();raise
    # Import completed V14 independently detected high-risk originals: no reprocessing.
    if OLDDET.is_file():
        with closing(ro(OLDDET)) as source,closing(sqlite3.connect(DATABASE)) as db:
            sql(db)
            completed=source.execute("""SELECT page_key,status,source_sha,source_ocr_jpg_sha,
                     detected_v6_regions,new_region_count,source_page_v6_json,completed_utc
                     FROM independent_page_detection WHERE status='DETECTION_DONE'""").fetchall()
            for key,det_status,sha,imgsha,count,new_count,path,timestamp in completed:
                stored=db.execute("SELECT source_sha FROM pages WHERE page_key=?",(key,)).fetchone()
                if not stored or stored[0]!=sha:raise ValueError("Reusing V14 detector with mismatched source")
                db.execute("""UPDATE pages SET independent_det_status='DONE_REUSED_V14',
                    independent_region_count=?,independent_unmatched_count=?,
                    independent_detection_evidence_file=?,independent_image_origin='FROZEN_V14_JPEG',
                    independent_raster_sha=?, independent_checked_at=?
                    WHERE page_key=? AND independent_det_status='PENDING'""",
                   (count,new_count,path,imgsha,timestamp,key))
            # 1,501 V14 source pages already have full region V6 text readback.
            # Preserve this as reused evidence, without running OCR twice.
            reviewed=db.execute("SELECT page_key FROM pages WHERE independent_det_status='DONE_REUSED_V14'").fetchall()
            db.executemany("""UPDATE pages SET
              independent_rec_status='DONE_REUSED_V14',
              independent_recognized_count=independent_unmatched_count,
              independent_rec_checked_at=?
              WHERE page_key=? AND independent_rec_status='PENDING'""",
              ((utc(),item[0]) for item in reviewed))
            db.commit()
    print(json.dumps(status(),ensure_ascii=False,indent=2))
def status():
    with closing(sqlite3.connect(DATABASE)) as db:
        source=db.execute("SELECT count(*),SUM(file_exists),SUM(page_count),SUM(machine_rows),SUM(machine_error_pages) FROM sources").fetchone()
        pages=db.execute("SELECT independent_det_status,count(*) FROM pages GROUP BY independent_det_status").fetchall()
        risk=db.execute("SELECT risk,count(*) FROM pages GROUP BY risk").fetchall()
        rec=db.execute("SELECT independent_rec_status,count(*) FROM pages GROUP BY independent_rec_status").fetchall()
        open_docs=db.execute("""SELECT count(*) FROM (
            SELECT source_sha FROM pages WHERE independent_det_status='PENDING' GROUP BY source_sha
            )""").fetchone()[0]
        issues=db.execute("SELECT count(*) FROM pages WHERE machine_issue_reason!=''").fetchone()[0]
        raster_missing=db.execute("SELECT count(*) FROM pages WHERE original_raster=''").fetchone()[0]
        nonempty_sources=db.execute("SELECT count(distinct source_sha) FROM pages").fetchone()[0]
        approved=db.execute("SELECT count(*) FROM pages WHERE source_truth_status='SOURCE_TRUTH_VERIFIED'").fetchone()[0]
    return dict(as_of=utc(),source_PDFs=source[0],source_files_present=source[1],
        total_pages=source[2],original_machine_rows=source[3],machine_error_pages=source[4],
        independent_detector_by_state=dict(pages),
        independent_text_readback_by_state=dict(rec),
        risk_tiers=dict(risk),
        source_PDFs_with_pending_independent_detection=open_docs,
        source_PDFs_without_any_page_checkpoint=source[0]-nonempty_sources,
        pages_with_any_machine_risk_evidence=issues,
        original_machine_raster_path_blank=raster_missing,
        source_pages_authoritatively_verified=approved,
        source_priced_row_recall_known=False,auto_publish_price=False)
def export():
    report=status()
    with closing(sqlite3.connect(DATABASE)) as db:
        db.row_factory=sqlite3.Row
        data=[dict(x) for x in db.execute("""SELECT
            s.source_id,s.sha,s.source_file,s.page_count,s.machine_rows,
            s.machine_error_pages,
            sum(p.independent_det_status IN ('DONE_REUSED_V14','DONE_V16')) AS independently_checked_pages,
            sum(p.independent_det_status NOT IN ('DONE_REUSED_V14','DONE_V16')) AS still_open_pages,
            sum(p.machine_issue_reason!='') AS known_machine_risk_pages,
            sum(p.independent_unmatched_count) AS independent_new_text_boxes,
            sum(p.source_truth_status='SOURCE_TRUTH_VERIFIED') AS source_truth_verified_pages
            FROM sources s LEFT JOIN pages p ON p.source_sha=s.sha GROUP BY s.sha
            ORDER BY still_open_pages DESC,known_machine_risk_pages DESC,s.source_id""")]
    dest=OUT/"V16-1349-PDF-ACCEPTANCE-AND-UNRESOLVED-REGISTER.csv"
    with dest.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
    report.update(source_dossiers=len(data),source_dossier_report=str(dest),
                  full_source_complete_machine_readonly_check=True,
                  complete_statistical_acceptance=False,
                  no_source_row_accuracy_claim=True)
    (OUT/"V16-LIVE-ACCEPTANCE-STATUS.json").write_text(
        json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=["init","status","export"])
    opt=p.parse_args()
    if opt.command=="init":init()
    elif opt.command=="status":print(json.dumps(status(),ensure_ascii=False,indent=2))
    else:export()
