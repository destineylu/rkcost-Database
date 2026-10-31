"""Full frozen-machine-corpus precision pre-audit, READ-ONLY source DB.

Checks ALL page checkpoints and row drafts; creates separate durable QA
evidence. Flags are NOT source-image validation or approval. Original PDFs
and the existing parser/checkpoints/production pricing are unchanged.
"""
from __future__ import annotations
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import csv,json,re,sqlite3,sys

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
DB=BASE/"machine-drafts.sqlite3"
OUT=BASE/"quality-precision-20261019"
PRICE_FILE=re.compile(r"清单|工程量|报价|结算|预算|造价|询价|计价|单价|报价单|quotation|BOQ|unit.price|价格",re.I)
SECONDARY_FILE=re.compile(r"合同|招标|投标|采购|结算|bill|contract",re.I)
FORMAL_REQUIRED=("item_name","unit","quantity","unit_price","amount")
NUM=re.compile(r"^[+-]?\d+(?:\.\d+)?$")

def dec(value):
    s=str(value or "").strip().replace(",","").replace("，","").replace("￥","").replace("¥","")
    if not NUM.fullmatch(s):return None
    try:return Decimal(s)
    except InvalidOperation:return None

def fixed_numeric(r):
    q,p,a=[dec(r[k]) for k in ("quantity","unit_price","amount")]
    if any(x is None for x in (q,p,a)):
        return "NOT_COMPARABLE", "", "", ""
    expected=q*p
    delta=a-expected
    if r["arithmetic_status"]=="PASS_WITH_FREQUENCY":
        return "FREQUENCY_BASIS_NOT_INDEPENDENTLY_VERIFIED",str(expected),str(delta),""
    if abs(delta)<=Decimal(".01"):
        return "EXACT_CENT_MATCH",str(expected),str(delta),""
    return "STRICT_AMOUNT_DIFFERENCE",str(expected),str(delta),"HIGH" if abs(delta)>=Decimal("100") else "CHECK"

def atomic_csv(path,rows,columns):
    temp=path.with_suffix(".tmp")
    with temp.open("w",encoding="utf-8-sig",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=columns,extrasaction="ignore")
        writer.writeheader();writer.writerows(rows)
    temp.replace(path)

def write_obj(path,obj):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
    temp.replace(path)

def run():
    OUT.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",uri=True,timeout=25)) as db:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA busy_timeout=25000")
        integrity=db.execute("PRAGMA integrity_check").fetchone()[0]
        fk=db.execute("PRAGMA foreign_key_check").fetchall()
        docs=[dict(r) for r in db.execute("SELECT * FROM source_documents")]
        pages=[dict(r) for r in db.execute("""
            SELECT c.*,d.source_path,d.document_role,d.page_count AS declared_pages
            FROM machine_page_checkpoint c JOIN source_documents d ON d.sha=c.source_sha256
            ORDER BY c.source_id,c.page_number
        """)]
        rows=[dict(r) for r in db.execute("""
            SELECT r.*, c.status AS page_status,c.method AS page_method,
                   d.source_path,d.document_role
            FROM machine_row_drafts r
            JOIN machine_page_checkpoint c ON c.page_key=r.page_key
            JOIN source_documents d ON d.sha=r.source_sha256
            ORDER BY r.source_id,r.page_number,r.row_index
        """)]
        formal_nonmachine=db.execute("""
            SELECT count(*) FROM machine_row_drafts WHERE draft_status!='MACHINE_DRAFT'
        """).fetchone()[0]
    if len(pages)!=14265 or len(docs)!=1349 or integrity!="ok" or fk or formal_nonmachine:
        raise RuntimeError("Frozen corpus preflight failed")
    state=Counter(p["status"] for p in pages)
    if sum(state.values())!=14265:raise RuntimeError("Page coverage arithmetic failed")
    arith=Counter(); models=Counter(); completeness=Counter()
    problem=[]; pagekey_to_rows=defaultdict(list)
    repeated=defaultdict(list)
    for r in rows:
        stat,calc,delta,severity=fixed_numeric(r)
        arith[stat]+=1
        models[r["arithmetic_status"]]+=1
        missing=[k for k in FORMAL_REQUIRED if not str(r.get(k) or "").strip()]
        completeness["rows_all_five_nonblank" if not missing else "rows_any_missing"]+=1
        key=(r["source_sha256"],r["page_number"],*(str(r[k] or "").strip() for k in FORMAL_REQUIRED))
        repeated[key].append(r)
        pagekey_to_rows[r["page_key"]].append(r)
        issues=[]
        if stat=="STRICT_AMOUNT_DIFFERENCE":issues.append("P0_STRICT_AMOUNT_DIFFERENCE")
        elif stat=="NOT_COMPARABLE":issues.append("P1_PRICE_OR_QTY_NOT_NUMERIC")
        elif stat=="FREQUENCY_BASIS_NOT_INDEPENDENTLY_VERIFIED":issues.append("P1_FREQUENCY_FORMULA_UNVERIFIED")
        if r["arithmetic_status"] in ("MISMATCH","INVALID_NUMBER") and stat!="STRICT_AMOUNT_DIFFERENCE":
            issues.append("MODEL_ARITHMETIC_FLAG")
        if missing:issues.append("MISSING_FIELDS:"+",".join(missing))
        if r["review_status"]=="REVIEW_REQUIRED":issues.append("MODEL_ROW_REVIEW_REQUIRED")
        if issues:
            problem.append(dict(source_id=r["source_id"],page=r["page_number"],
              page_key=r["page_key"],draft_id=r["draft_id"],
              risk=";".join(issues),severity=severity,
              item_name=r["item_name"],specification=r["project_feature"],
              unit=r["unit"],quantity=r["quantity"],unit_price=r["unit_price"],
              printed_machine_amount=r["amount"],independent_expected=calc,
              independent_difference=delta,model_arithmetic=r["arithmetic_status"],
              source_file=r["source_path"],source_original_not_yet_visual_checked=True))
    duplicates=[]
    for key,items in repeated.items():
        if len(items)>1 and all(key[2:]):
            duplicates.append(dict(source_id=items[0]["source_id"],page=items[0]["page_number"],
              count=len(items),draft_ids=";".join(r["draft_id"] for r in items),
              item_name=items[0]["item_name"],quantity=items[0]["quantity"],
              unit_price=items[0]["unit_price"],amount=items[0]["amount"],
              warning="SAME_FIELDS_WITHIN_SAME_PAGE_NOT_PROVEN_DUPLICATE"))
    missing_src=[]; errors=[]; zero=[]
    for p in pages:
        price_title=bool(PRICE_FILE.search(Path(p["source_path"]).name))
        secondary=bool(SECONDARY_FILE.search(Path(p["source_path"]).name))
        if p["status"]=="ERROR":
            errors.append(dict(source_id=p["source_id"],page=p["page_number"],
                source_sha=p["source_sha256"],source_file=p["source_path"],
                error=p["error"],attempts=p["attempts"],must_retry_and_verify=True))
            continue
        if p["draft_count"]!=len(pagekey_to_rows.get(p["page_key"],[])):
            missing_src.append(dict(source_id=p["source_id"],page=p["page_number"],
                expected_checkpoint=p["draft_count"],observed_drafts=len(pagekey_to_rows.get(p["page_key"],[])),
                reason="PAGE_ROW_COUNT_INCONSISTENCY"))
        if p["draft_count"]==0:
            risk=("P1_PRICE_NAMED_ZERO_DRAFT" if price_title else
                   "P2_LONG_NATIVE_TEXT_ZERO_DRAFT" if (p["native_text_chars"] or 0)>=200 else
                   "P3_CONTRACT_NAMED_ZERO_DRAFT" if secondary else
                   "P4_ZERO_DRAFT_UNCLASSIFIED")
            if p["method"]=="PREOCR_SKIP_DRAWING_V1":
                risk="SOURCE_DRAWING_SKIPPED_REVIEW_NOT_PRICE_VERIFIED"
            zero.append(dict(source_id=p["source_id"],page=p["page_number"],
                page_key=p["page_key"],source_sha=p["source_sha256"],
                source_file=p["source_path"],status=p["status"],method=p["method"],
                native_text_chars=p["native_text_chars"],risk=risk,
                reason=str(p["review_reason"] or "")[:700],
                actual_source_price_rows_unverified=True))
    source_path_missing=[d for d in docs if not Path(d["source_path"]).is_file()]
    # Independent persisted row-amount QC is not a printed-source field accuracy score.
    summary=dict(created_utc=datetime.now(timezone.utc).isoformat(),
      scope="All 1349 frozen PDF sources, 14265 machine page checkpoints, all machine draft rows",
      method="SQLite readonly complete audit; separate source PDF visual inspection required",
      source_documents=len(docs),source_path_missing=len(source_path_missing),
      total_pages=len(pages),page_status=dict(state),
      attempted_all_pages=True,processed_without_error=len(pages)-state["ERROR"],
      machine_row_drafts=len(rows),rows_model_arithmetic=dict(models),
      independent_arithmetic=dict(arith),field_completeness=dict(completeness),
      row_issue_queue=len(problem),identical_field_groups_on_same_source_page=len(duplicates),
      zero_draft_pages=len(zero),zero_draft_categories=dict(Counter(x["risk"] for x in zero)),
      processing_error_pages=len(errors),
      checkpoint_vs_rows_discrepancies=len(missing_src),
      database_integrity=integrity,foreign_key_errors=len(fk),
      frozen_machine_non_drafts=formal_nonmachine,
      printed_source_recall=None,printed_source_field_accuracy=None,
      reviewer_original_image_checked=False,production_price_approvals_added=0,
      source_db_modified=False,formal_price_database_modified=False,
      warning="Arithmetic is only internal consistency; a page with no machine drafts is NOT automatically an omitted-price page",
      output_directory=str(OUT))
    atomic_csv(OUT/"independent-row-errors-and-missing-fields.csv",problem,
               list(problem[0]) if problem else ["draft_id"])
    atomic_csv(OUT/"zero-draft-pages-to-triage.csv",zero,
               list(zero[0]) if zero else ["page_key"])
    atomic_csv(OUT/"processing-error-pages.csv",errors,
               list(errors[0]) if errors else ["page"])
    atomic_csv(OUT/"same-page-identical-draft-suspects.csv",duplicates,
               list(duplicates[0]) if duplicates else ["source_id"])
    atomic_csv(OUT/"checkpoint-row-count-inconsistencies.csv",missing_src,
               list(missing_src[0]) if missing_src else ["source_id"])
    write_obj(OUT/"machine-precision-preflight-summary.json",summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=="__main__":run()
