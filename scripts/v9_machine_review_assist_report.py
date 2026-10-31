"""Generate a read-only, bounded machine QA triage snapshot for V9.

Snapshot is NOT a human review or price approval and does not change V9
state, machine draft rows, or formal price revision/publication records.
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime,timezone
from pathlib import Path
import json
from backend.workbench import v9_review_triage as triage
from backend.workbench import v9_queue_store as store

def main():
    items=store.listing()
    groups=triage.grouped(items)
    risk=Counter(triage.row_triage(x)["risk"] for x in items)
    details=[]
    for x in items:
        t=triage.row_triage(x)
        details.append(dict(
          item_key=x["key"],original_sha256=x["original_sha"],
          source_id=x["source_id"],source_page=x["page"],
          category=x["category"],current_review_state=x["state"],
          machine_risk=t["risk"],numerical_arithmetic_consistency=t["arithmetic_checked"],
          machine_source_cross_text=t["evidence"],
          fields_still_missing=t["missing_context"],
          formal_price_approval=False,human_verified=False))
    summary=dict(generated_utc=datetime.now(timezone.utc).isoformat(),
      scope="Original 73 isolated V9 candidates plus 39 SHA-verified F0077 native-PDF priced-row addenda; source PDF coverage remains source-scoped",
      scanned_total=len(details),machine_risk_groups=dict(risk),
      recovered_source_pages=sum(g["category"]=="recovered" for g in groups),
      unresolved_amount_pages=sum(g["category"]=="amount_anomaly" for g in groups),
      source_page_groups=[dict(source_id=g["source_id"],page=g["page"],
         category=g["category"],count=g["row_count"],
         machine_cross_text=g["verified_two_text"],
         scan_item_unit_review=g["needs_scan_name_unit"],
         amount_exception_review=g["needs_exception"]) for g in groups],
      no_human_approval_assumed=True,does_not_modify_any_db=True,
      no_formal_price_insertion=True,rows=details)
    target=store.DB.parent/"machine-v9-risk-triage-20261018.json"
    if len(details)!=112 or dict(risk)!={"CROSS_TEXT_ARITHMETIC":40,
                        "SOURCE_NATIVE_ADDENDUM":39,
                        "SCAN_NAME_UNIT":16,"EXCEPTION_MANUAL":17}:
        raise RuntimeError("V9 cohort changed; refuse to call this 112-row evidence inventory")
    target.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(dict(path=str(target),risk=dict(risk),
        recovered_source_pages=summary["recovered_source_pages"],
        unresolved_amount_pages=summary["unresolved_amount_pages"],
        machine_triage_only=True),ensure_ascii=False,indent=2))
if __name__=="__main__":main()
