"""Independent V9 staging-only human review database (never publishes prices)."""
import sqlite3,json,re,csv
from pathlib import Path
from hashlib import sha256
from decimal import Decimal
from contextlib import closing
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[2]
SOURCE=ROOT/"data/pdf-corpus-full-completion-01/v9-isolated-audit-20261018"
DB=ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
FIELDS=("item_name","specification","unit","quantity","unit_price","amount","tax_basis","supply_mode","price_stage")
STATES=("PENDING","NEEDS_EVIDENCE","EXCLUDED","REVIEWED_FOR_HANDOFF")
USER_STATES=set(STATES[1:])
SCHEMA="""
CREATE TABLE IF NOT EXISTS items(
 key TEXT PRIMARY KEY, category TEXT NOT NULL,source_id TEXT NOT NULL,
 page INTEGER NOT NULL,source_sha TEXT NOT NULL,source_file TEXT NOT NULL,
 original_json TEXT NOT NULL,original_sha TEXT NOT NULL,
 current_json TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'PENDING',
 version INTEGER NOT NULL DEFAULT 0,reviewer TEXT,updated TEXT NOT NULL,
 CHECK(category IN ('recovered','amount_anomaly')),
 CHECK(state IN ('PENDING','NEEDS_EVIDENCE','EXCLUDED','REVIEWED_FOR_HANDOFF')));
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,key TEXT NOT NULL REFERENCES items(key),
 version INTEGER NOT NULL,actor TEXT NOT NULL,action TEXT NOT NULL,
 reason TEXT NOT NULL,before_json TEXT NOT NULL,after_json TEXT NOT NULL,
 created TEXT NOT NULL,UNIQUE(key,version));
CREATE INDEX IF NOT EXISTS idx_v9_state ON items(state,source_id);
CREATE TABLE IF NOT EXISTS reviewer_grants(
 actor_id TEXT NOT NULL, source_sha TEXT NOT NULL,
 can_review INTEGER NOT NULL DEFAULT 0 CHECK(can_review IN (0,1)),
 provisioned_by TEXT NOT NULL, granted_utc TEXT NOT NULL,
 PRIMARY KEY(actor_id,source_sha));
CREATE TABLE IF NOT EXISTS grant_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT NOT NULL,
 source_sha TEXT NOT NULL, old_value INTEGER NOT NULL,
 new_value INTEGER NOT NULL, provisioned_by TEXT NOT NULL,
 reason TEXT NOT NULL, created TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS v9_events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT,'V9 audit events are immutable'); END;
CREATE TRIGGER IF NOT EXISTS v9_events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT,'V9 audit events cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS v9_grants_log_no_update BEFORE UPDATE ON grant_events
BEGIN SELECT RAISE(ABORT,'V9 grant events are immutable'); END;
CREATE TRIGGER IF NOT EXISTS v9_grants_log_no_delete BEFORE DELETE ON grant_events
BEGIN SELECT RAISE(ABORT,'V9 grant events cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS v9_items_source_immutable BEFORE UPDATE ON items
WHEN OLD.key != NEW.key OR OLD.category != NEW.category OR
 OLD.source_id != NEW.source_id OR OLD.page != NEW.page OR
 OLD.source_sha != NEW.source_sha OR OLD.source_file != NEW.source_file OR
 OLD.original_json != NEW.original_json OR OLD.original_sha != NEW.original_sha
BEGIN SELECT RAISE(ABORT,'Original V9 evidence cannot be modified'); END;
CREATE TRIGGER IF NOT EXISTS v9_items_no_delete BEFORE DELETE ON items
BEGIN SELECT RAISE(ABORT,'V9 queue items cannot be deleted'); END;
"""
def timestamp():return datetime.now(timezone.utc).isoformat()
def canonical(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"))
def digest(x):return sha256(canonical(x).encode("utf-8")).hexdigest()
def connection(path=DB,ro=False):
    path=Path(path)
    if not ro:path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect("file:"+path.resolve().as_posix()+("?mode=ro" if ro else "?mode=rwc"),
                       uri=True,timeout=15)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db
def newest(pattern,root=SOURCE):return sorted(Path(root).glob(pattern))[-1]
def source_rows(root=SOURCE):
    a=json.loads(newest("v9-recovery-*.json",root).read_text("utf8"))
    b=json.loads(newest("v9-three-recovered-*.json",root).read_text("utf8"))
    c=json.loads(newest("v9-41-ai-image-inspection-*.json",root).read_text("utf8"))
    if (len(a),len(b),len(c))!=(34,22,41):raise ValueError("V9 source count changed")
    rows=[]
    for z in a+b:
        sid=z["source_id"];page=int(z["source_pdf_page"])
        key=f"V9:R:{sid}:{page}:{z['printed_ordinal']}"
        editable={k:"" for k in FIELDS}
        editable.update({k:str(z.get(k) or "") for k in
                       ("item_name","unit","quantity","unit_price","amount")})
        rows.append(dict(key=key,category="recovered",source_id=sid,page=page,
          source_sha=z["source_sha256"],source_file=z["source_pdf_path"],
          original=z,current=editable))
    open_errors=[x for x in c if x["risk_class"]!="SOURCE_PRINTED_FREQUENCY_ARITHMETIC_MATCH"
                   and x["visual_issue_category"]!="PRINTED_FREQUENCY_MULTIPLIER_VISUAL_MATCH"]
    if len(open_errors)!=17:raise ValueError("V9 unresolved anomaly count changed")
    for z in open_errors:
        editable={k:"" for k in FIELDS}
        editable.update(dict(quantity=str(z.get("proposed_quantity") or z["quantity"]),
         unit_price=str(z.get("proposed_unit_rate") or z["unit_price"]),
         amount=str(z.get("proposed_amount") or z["machine_amount"])))
        rows.append(dict(key="V9:A:"+str(z["draft_id"]),category="amount_anomaly",
         source_id=z["source_id"],page=int(z["page"]),
         source_sha=z["source_pdf_sha256"],source_file=z["source_pdf"],
         original=z,current=editable))
    if len(rows)!=73 or len({x["key"] for x in rows})!=73:raise ValueError("V9 duplicate IDs")
    return rows
def initialize(path=DB):
    with closing(connection(path)) as db:
        db.executescript(SCHEMA)
        cols={x[1] for x in db.execute("PRAGMA table_info(events)")}
        if "previous_hash" not in cols or "event_hash" not in cols:
            if db.execute("SELECT count(*) FROM events").fetchone()[0]:
                raise ValueError("Existing audit events need safe external migration")
            for col in ("previous_hash","event_hash"):
                if col not in cols:
                    db.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
        db.commit()
def import_rows(path=DB,root=SOURCE):
    data=source_rows(root)
    initialize(path)
    with closing(connection(path)) as db:
        created=0
        db.execute("BEGIN IMMEDIATE")
        try:
            for z in data:
                chk=digest(z["original"])
                old=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",(z["key"],)).fetchone()
                if old:
                    if old["original_sha"]!=chk or old["source_sha"]!=z["source_sha"]:
                        raise ValueError("Import source evidence changed: "+z["key"])
                    continue
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                       original_json,original_sha,current_json,updated)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (z["key"],z["category"],z["source_id"],z["page"],z["source_sha"],
                        z["source_file"],canonical(z["original"]),chk,canonical(z["current"]),timestamp()))
                created+=1
            db.commit()
        except Exception:
            db.rollback();raise
        group=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
        if group not in ({"recovered":56,"amount_anomaly":17},
                         {"recovered":61,"amount_anomaly":17},
                         {"recovered":95,"amount_anomaly":17},
                         {"recovered":531,"amount_anomaly":17},
                         {"recovered":531,"amount_anomaly":252},
                         {"recovered":539,"amount_anomaly":252},
                         {"recovered":1145,"amount_anomaly":252},
                         {"recovered":1202,"amount_anomaly":252}):
            raise ValueError("Wrong registry queue population")
        known={r["key"] for r in data}
        extra={r[0] for r in db.execute("SELECT key FROM items")} - known
        supplements={"V9:R:F0077:3:1.1","V9:R:F0077:3:1.2",
                     "V9:R:F0077:6:6.1","V9:R:F0077:6:6.6",
                     "V9:R:F0077:6:6.8"}
        if group["recovered"]==61 and extra!=supplements:
            raise ValueError("Unknown first addendum records")
        if group["recovered"] in (95,531,539,1145,1202):
            manifest=json.loads((SOURCE/"f0077-remaining-pages-native-priced-reconciliation.json").read_text("utf8"))
            additional={f"V9:R:F0077:{r['source_pdf_page']}:{r['printed_ordinal']}" for r in manifest["addenda"]}
            if len(additional)!=34:
                raise ValueError("F0077 source addendum changed")
            if group["recovered"] in (531,539,1145,1202):
                from scripts.v10_stage_three_pdfs import key_for,MANIFEST
                source=json.loads(MANIFEST.read_text("utf8"))
                v10={key_for(z) for z in source["candidates"]}
                if len(v10)!=436:
                    raise ValueError("V10 436 import manifest invalid")
                unverified=set()
                if group["recovered"] in (539,1145,1202):
                    from scripts.v10_stage_remaining8_source import evidence,itemkey
                    unverified={itemkey(z) for z in evidence()}
                    if len(unverified)!=8:
                        raise ValueError("Missing eight source-native OCR unresolved items")
                v12=set()
                if group["recovered"] in (1145,1202):
                    from scripts.v12_stage_606_boq_candidates import manifest_items
                    v12={record["key"] for record in manifest_items()}
                    if len(v12)!=606:
                        raise ValueError("V12 strict machine candidate manifest changed")
                v13=set()
                if group["recovered"]==1202:
                    from scripts.v13_stage_dualocr_57 import manifest_items as v13_rows
                    v13={record["key"] for record in v13_rows()}
                    if len(v13)!=57:
                        raise ValueError("V13 dual-engine source candidate manifest changed")
                if group["amount_anomaly"]==252:
                    from scripts.v10_stage_amount235_to_v9 import get_rows,key_for as key_for_a
                    anomalies={key_for_a(z) for z in get_rows()}
                    if len(anomalies)!=235 or extra!=supplements|additional|v10|unverified|v12|v13|anomalies:
                        raise ValueError("Unknown V10/V12 source candidates in sidecar queue")
                elif extra!=supplements|additional|v10|unverified|v12|v13:
                    raise ValueError("Unknown V10/V12 source candidates")
            elif extra!=supplements|additional:
                raise ValueError("Unknown second addendum records")
        return dict(imported=created,total=sum(group.values()),by_category=group,
                    integrity=db.execute("PRAGMA integrity_check").fetchone()[0],
                    database=str(path))
def import_f0077_native_gaps(path=DB):
    """Append exactly five source-native reconciled candidates, idempotently.

    Requires independent word boxes, source PDF SHA and exact printed maths.
    The immutable baseline 73 items and their reviewer edits are untouched.
    """
    evidence=SOURCE/"f0077-native-missing-price-reconciliation.json"
    manifest=json.loads(evidence.read_text("utf8"))
    rows=manifest["addenda"]
    expected={(3,"1.1"),(3,"1.2"),(6,"6.1"),(6,"6.6"),(6,"6.8")}
    if len(rows)!=5 or {(int(r["source_pdf_page"]),r["printed_ordinal"])
                           for r in rows}!=expected:
        raise ValueError("F0077 native missing cohort inconsistent")
    if manifest.get("complete_coverage_claim_for_entire_pdf") is not False:
        raise ValueError("Must retain page-scoped coverage boundary")
    pdf=Path(rows[0]["source_pdf_path"])
    if not pdf.is_file() or pdf.is_symlink():
        raise ValueError("Original verified PDF unavailable")
    with pdf.open("rb") as f:
        file_hash=sha256()
        while chunk:=f.read(1024*1024):
            file_hash.update(chunk)
    if file_hash.hexdigest()!=manifest["source_sha256"]:
        raise ValueError("F0077 source PDF hash mismatch")
    with closing(connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            before=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if before not in ({"recovered":56,"amount_anomaly":17},
                             {"recovered":61,"amount_anomaly":17},
                             {"recovered":95,"amount_anomaly":17}):
                raise ValueError("Unexpected review queue counts")
            created=0
            for item in rows:
                if item["source_sha256"]!=manifest["source_sha256"] or (
                   item["source_pdf_path"]!=str(pdf)):
                    raise ValueError("Source PDF not identical")
                if set(item["source_evidence"]["native_pdf_word_boxes"])!=(
                   {"printed_ordinal","quantity","unit","unit_price","amount"}):
                    raise ValueError("Native printed word evidence incomplete")
                q,p,a=(num(item[k]) for k in ("quantity","unit_price","amount"))
                if None in (q,p,a) or abs(q*p-a)>Decimal(".01"):
                    raise ValueError("Printed price arithmetic failed")
                ordinal=item["printed_ordinal"];page=int(item["source_pdf_page"])
                key=f"V9:R:F0077:{page}:{ordinal}"
                fields={k:"" for k in FIELDS}
                fields.update({k:str(item.get(k) or "") for k in
                               ("item_name","unit","quantity","unit_price","amount")})
                fp=digest(item)
                existing=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",
                                    (key,)).fetchone()
                if existing:
                    if existing["original_sha"]!=fp or existing["source_sha"]!=item["source_sha256"]:
                        raise ValueError("Imported gap source changed "+key)
                    continue
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                          original_json,original_sha,current_json,updated)
                          VALUES(?,?,?,?,?,?,?,?,?,?)""",
                          (key,"recovered","F0077",page,item["source_sha256"],
                           str(pdf),canonical(item),fp,canonical(fields),timestamp()))
                created+=1
            after=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if after not in ({"recovered":61,"amount_anomaly":17},
                              {"recovered":95,"amount_anomaly":17}):
                raise ValueError("F0077 addendum unexpected final queue count")
            db.commit()
            return {"inserted":created,"total":sum(after.values()),"category_counts":after}
        except Exception:
            db.rollback()
            raise

def import_f0077_remaining_native_pages(path=DB):
    """Add only 34 source-verified priced rows from F0077 pages 5,7,8,9.

    Tax and discount adjustment lines remain separate source evidence, not
    priced row candidates. V9 review and formal price status remain pending.
    """
    manifest=json.loads((SOURCE/"f0077-remaining-pages-native-priced-reconciliation.json").read_text("utf8"))
    data=manifest["addenda"]
    from collections import Counter
    count=dict(Counter(int(r["source_pdf_page"]) for r in data))
    if len(data)!=34 or count!={5:11,7:11,8:7,9:5} or manifest["excluded_tax_discount_count"]!=2:
        raise ValueError("Incomplete F0077 remaining-page source audit")
    src=Path(data[0]["source_pdf_path"])
    if not src.is_file() or src.is_symlink():raise ValueError("Original PDF unavailable")
    h=sha256()
    with src.open("rb") as f:
        while blob:=f.read(1024*1024):h.update(blob)
    if h.hexdigest()!=manifest["source_sha256"]:
        raise ValueError("Original PDF SHA changed")
    with closing(connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            before=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if before not in ({"recovered":61,"amount_anomaly":17},
                              {"recovered":95,"amount_anomaly":17}):
                raise ValueError("First F0077 addendum not staged, refuse out-of-order import")
            created=0
            for source in data:
                if source["source_sha256"]!=manifest["source_sha256"] or source["source_pdf_path"]!=str(src):
                    raise ValueError("Mismatched source PDF in new record")
                if set(source["source_evidence"]["native_pdf_word_boxes"])!=(
                   {"printed_ordinal","quantity","unit","unit_price","amount"}):
                    raise ValueError("Missing printed source geometry")
                q,p,a=(num(source[k]) for k in ("quantity","unit_price","amount"))
                if None in (q,p,a) or abs(q*p-a)>Decimal(".01"):
                    raise ValueError("Arithmetic not verifiable")
                page=int(source["source_pdf_page"])
                ordinal=str(source["printed_ordinal"])
                key=f"V9:R:F0077:{page}:{ordinal}"
                current={k:"" for k in FIELDS}
                current.update({k:str(source.get(k) or "") for k in
                                ("item_name","unit","quantity","unit_price","amount")})
                sha=digest(source)
                existing=db.execute("SELECT original_sha,source_sha FROM items WHERE key=?",(key,)).fetchone()
                if existing:
                    if existing["original_sha"]!=sha or existing["source_sha"]!=source["source_sha256"]:
                        raise ValueError("Conflicting row evidence "+key)
                    continue
                db.execute("""INSERT INTO items(key,category,source_id,page,source_sha,source_file,
                      original_json,original_sha,current_json,updated) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                      (key,"recovered","F0077",page,source["source_sha256"],
                       str(src),canonical(source),sha,canonical(current),timestamp()))
                created+=1
            final=dict(db.execute("SELECT category,count(*) FROM items GROUP BY category").fetchall())
            if final!={"recovered":95,"amount_anomaly":17}:
                raise ValueError("Incomplete insertion of 34 remaining-page line items")
            db.commit()
            return dict(imported=created,total=112,groups=final)
        except Exception:
            db.rollback()
            raise

def decode(row):
    x=dict(row)
    x["original"]=json.loads(x.pop("original_json"))
    x["current"]=json.loads(x.pop("current_json"))
    if digest(x["original"])!=x["original_sha"]:
        raise ValueError("Original V9 evidence fingerprint changed")
    return x

def source_granted(actor_id,source_sha,path=DB):
    with closing(connection(path,ro=True)) as db:
        r=db.execute("SELECT can_review FROM reviewer_grants WHERE actor_id=? AND source_sha=?",
                     (str(actor_id),source_sha)).fetchone()
        return bool(r and r[0]==1)

def permitted_sources(actor_id,path=DB):
    with closing(connection(path,ro=True)) as db:
        return {r[0] for r in db.execute(
            "SELECT source_sha FROM reviewer_grants WHERE actor_id=? AND can_review=1",
            (str(actor_id),))}

def _verified_v12_held_pdf_source(source_sha):
    """Fail-closed operator-only allowlist for held-only source PDFs.

    294 V12 OCR source candidates do not all exist in V9 items yet.
    Their sources may be granted for *read-only inspection*, but only
    when the frozen full-machine source register agrees with the file SHA.
    """
    qa=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
    hold=qa/"V12-294-HOLD-NAME-UNIT-CODE-OR-PROVENANCE.csv"
    original=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/machine-drafts.sqlite3"
    if not hold.is_file() or not original.is_file():return False
    with hold.open("r",encoding="utf-8-sig",newline="") as f:
        records=list(csv.DictReader(f))
    if len(records)!=294:return False
    subset=[r for r in records if r.get("source_sha256")==source_sha and
            r.get("V12_STATUS")=="SOURCE_OCR_NEEDS_MORE_EVIDENCE_NOT_IN_V9"]
    if not subset or len({r.get("source_pdf") for r in subset})!=1:
        return False
    candidate=Path(subset[0]["source_pdf"])
    if not candidate.is_file() or candidate.is_symlink() or candidate.suffix.lower()!=".pdf":
        return False
    with closing(sqlite3.connect("file:"+original.resolve().as_posix()+"?mode=ro",uri=True)) as db:
        src=db.execute("SELECT source_path FROM source_documents WHERE sha=?",(source_sha,)).fetchone()
    if not src or candidate.resolve()!=Path(src[0]).resolve():
        return False
    h=sha256()
    with candidate.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()==source_sha

def grant_source(*,actor_id,source_sha,enabled,granted_by,reason,path=DB):
    # Provision only after a separately authorized, verified operator decision.
    # Deliberately no public HTTP grant endpoint and no automatic role grants.
    if not all(str(x).strip() for x in (actor_id,granted_by,reason)) or len(reason.strip())<8:
        raise ValueError("Approver identity and explicit reason required")
    if str(actor_id)==str(granted_by):raise ValueError("Self-grant forbidden")
    if enabled not in (True,False):raise ValueError("Boolean permission required")
    with closing(connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if not db.execute("SELECT 1 FROM items WHERE source_sha=? LIMIT 1",(source_sha,)).fetchone():
                if not _verified_v12_held_pdf_source(source_sha):
                    raise ValueError("Unknown verified V9/V12 original PDF")
            prior=db.execute("SELECT can_review FROM reviewer_grants WHERE actor_id=? AND source_sha=?",
                             (str(actor_id),source_sha)).fetchone()
            old=int(prior[0]) if prior else 0
            new=int(enabled)
            if old==new:
                db.rollback()
                return False
            db.execute("""INSERT INTO reviewer_grants(actor_id,source_sha,can_review,provisioned_by,granted_utc)
                          VALUES(?,?,?,?,?) ON CONFLICT(actor_id,source_sha)
                          DO UPDATE SET can_review=excluded.can_review,
                          provisioned_by=excluded.provisioned_by,granted_utc=excluded.granted_utc""",
                       (str(actor_id),source_sha,new,str(granted_by),timestamp()))
            if old!=new:
                db.execute("INSERT INTO grant_events(actor_id,source_sha,old_value,new_value,provisioned_by,reason,created) VALUES(?,?,?,?,?,?,?)",
                           (str(actor_id),source_sha,old,new,str(granted_by),reason.strip(),timestamp()))
            db.commit()
            return old!=new
        except Exception:
            db.rollback();raise
def item(key,path=DB):
    with closing(connection(path,ro=True)) as db:
        r=db.execute("SELECT * FROM items WHERE key=?",(key,)).fetchone()
        return decode(r) if r else None
def listing(state="",category="",source="",path=DB):
    with closing(connection(path,ro=True)) as db:
        terms=[];params=[]
        for k,v in (("state",state),("category",category),("source_id",source)):
            if v:terms.append(k+"=?");params.append(v)
        sql="SELECT * FROM items"+(" WHERE "+" AND ".join(terms) if terms else "")+" ORDER BY source_id,page,key"
        return [decode(r) for r in db.execute(sql,params)]
def _verify_event_chain(db,key):
    rows=[dict(r) for r in db.execute("SELECT * FROM events WHERE key=? ORDER BY version",(key,))]
    prior=""
    for i,row in enumerate(rows,1):
        if row["version"]!=i or row["previous_hash"]!=prior:
            raise ValueError("V9 review history sequence broken")
        payload={k:row[k] for k in ("key","version","actor","action","reason","before_json","after_json","created","previous_hash")}
        if digest(payload)!=row["event_hash"]:
            raise ValueError("V9 review history checksum mismatch")
        if i>1 and rows[i-2]["after_json"]!=row["before_json"]:
            raise ValueError("V9 history snapshot continuity broken")
        prior=row["event_hash"]
    current=db.execute("SELECT version,current_json FROM items WHERE key=?",(key,)).fetchone()
    if current is None:raise KeyError("V9 item unavailable")
    if current["version"]!=len(rows) or (rows and rows[-1]["after_json"]!=current["current_json"]):
        raise ValueError("V9 item and immutable history diverged")
    return rows

def events(key,path=DB):
    with closing(connection(path,ro=True)) as db:
        return list(reversed(_verify_event_chain(db,key)))
def num(s):
    s=str(s).replace(",","").strip()
    if not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d{1,10})?",s):return None
    return Decimal(s)
def save(key,version,actor,state,reason,edited,checked,path=DB):
    if state not in USER_STATES or checked is not True:raise ValueError("Explicit source-image review required")
    if not 8<=len(reason.strip())<=2000:raise ValueError("Detailed review reason (8–2000 chars) required")
    fields={k:str(edited.get(k,"")).strip() for k in FIELDS}
    if any(len(v)>1600 or "\x00" in v for v in fields.values()):
        raise ValueError("Field value invalid")
    if state=="REVIEWED_FOR_HANDOFF":
        if any(not fields[k] for k in FIELDS):raise ValueError("All fields incl. tax, stage, supply and specification required")
        q,p,a=[num(fields[k]) for k in ("quantity","unit_price","amount")]
        if None in (q,p,a) or q<=0 or p<0 or a<0 or abs(q*p-a)>Decimal(".01"):
            raise ValueError("Quantity x unit-price does not match printed amount")
    if not str(actor):raise ValueError("Actor required")
    with closing(connection(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            r=db.execute("SELECT * FROM items WHERE key=?",(key,)).fetchone()
            if r is None:raise KeyError("Item unavailable")
            if r["version"]!=int(version):raise ValueError("Record changed: refresh and retry")
            previous=_verify_event_chain(db,key)
            if digest(json.loads(r["original_json"]))!=r["original_sha"]:
                raise ValueError("Frozen source evidence checksum mismatch")
            before=r["current_json"];after=canonical(fields);new_version=r["version"]+1
            result=db.execute("""UPDATE items SET current_json=?,state=?,version=?,reviewer=?,updated=?
                         WHERE key=? AND version=?""",
                         (after,state,new_version,str(actor),timestamp(),key,r["version"]))
            if result.rowcount!=1:raise ValueError("Concurrent change")
            created=timestamp()
            prev_hash=previous[-1]["event_hash"] if previous else ""
            values=dict(key=key,version=new_version,actor=str(actor),action=state,
                        reason=reason.strip(),before_json=before,after_json=after,
                        created=created,previous_hash=prev_hash)
            db.execute("""INSERT INTO events(key,version,actor,action,reason,before_json,after_json,created,previous_hash,event_hash)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (key,new_version,str(actor),state,reason.strip(),before,after,
                         created,prev_hash,digest(values)))
            db.commit()
        except Exception:
            db.rollback();raise
    return new_version
