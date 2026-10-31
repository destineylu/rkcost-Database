"""Source-native reconciliation for F0077 pages 3,4,6 (isolated V9 addendum).

Original SHA-verified PDF and current V9 queue. Each supplemental item has
independent native text, source word rectangles and decimal arithmetic.
'By Client' and section headings are inventory records, never fake prices.
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal
import json
import re
import pymupdf
from backend.workbench import v9_queue_store as store
from scripts.run_pdf_corpus_full import sources,ROOT,sha256

PAGES=(3,4,6)
LINE=re.compile(
 r"^\s*(\d{1,2}\.\d{1,3})\s+(.+?)\s{2,}(\d+(?:\.\d+)?)\s+"
 r"(Sum|Job|Sm|Nos|Pics|Pic|Lm|Times|Points)\s+"
 r"([\d,]+\.\d{2})\s+([\d,]+\.\d{2})(?:\s|$)",re.I)
ORDINAL=re.compile(r"^\s*(\d{1,2}\.\d{1,3})\s+")
HEAD=re.compile(r"^\d+\.0$")
EXPECTED_MISSING={(3,"1.1"),(3,"1.2"),(6,"6.1"),(6,"6.6"),(6,"6.8")}
EXPECTED_BYCLIENT={(3,"1.3"),(4,"2.9")}
OUTPUT=store.SOURCE/"f0077-native-missing-price-reconciliation.json"

def dec(text):
    return Decimal(str(text).replace(",",""))

def find_row_words(page,ordinal,quantity,unit,rate,amount):
    words=page.get_text("words",sort=True)
    anchors=[w for w in words if w[4]==ordinal and 55<w[0]<95]
    if len(anchors)!=1:
        raise ValueError("Printed item number must be unique and left aligned "+ordinal)
    cy=(anchors[0][1]+anchors[0][3])/2
    near=[w for w in words if abs((w[1]+w[3])/2-cy)<6]
    specs=[
      ("quantity",quantity,270,300),
      ("unit",unit,295,328),
      ("unit_price",rate,320,357),
      ("amount",amount,350,415)]
    found={}
    for role,raw,start,end in specs:
        matches=[w for w in near if w[4]==raw and start<=w[0]<end]
        if len(matches)!=1:
            raise ValueError(f"{ordinal} {role} ambiguous printed box {raw!r}: {len(matches)}")
        w=matches[0]
        found[role]={"raw":w[4],"bbox":[round(float(c),3) for c in w[:4]]}
    found["printed_ordinal"]={"raw":ordinal,
       "bbox":[round(float(c),3) for c in anchors[0][:4]]}
    return found

def reconcile():
    s=next(s for s in sources().values() if "F0077" in s["aliases"])
    pdf=ROOT/s["rel"]
    if sha256(pdf)!=s["sha"]:raise ValueError("Source PDF changed")
    existing={(x["page"],str(x["original"].get("printed_ordinal")))
              for x in store.listing(category="recovered",source="F0077")}
    records=[]
    addenda=[]
    with pymupdf.open(pdf) as doc:
        for n in PAGES:
            page=doc[n-1]
            found=set()
            for line in page.get_text("text",sort=True).splitlines():
                serial=ORDINAL.match(line)
                if not serial:continue
                num=serial.group(1)
                if num in found:raise ValueError("Duplicate printed ordinal "+num)
                found.add(num)
                if HEAD.fullmatch(num):
                    state="SOURCE_SECTION_HEADER"
                    note="章节标题，并非计价明细"
                elif (m:=LINE.match(line)) is not None:
                    ordinal,name,qty,unit,rate,amount=m.groups()
                    if abs(dec(qty)*dec(rate)-dec(amount))>Decimal(".01"):
                        raise ValueError("Native PDF arithmetic mismatch "+num)
                    state="IN_V9_REVIEW_QUEUE" if (n,num) in existing else "SOURCE_PRICE_MISSING_FROM_V9"
                    note=""
                    if state=="SOURCE_PRICE_MISSING_FROM_V9":
                        bound=find_row_words(page,num,qty,unit,rate,amount)
                        candidate=dict(version="V9_SOURCE_NATIVE_MISSING_PRICE_01",
                             source_id="F0077",source_pdf_page=n,printed_ordinal=num,
                             item_name=name.strip(),quantity=qty,unit=unit,
                             unit_price=rate,amount=amount,source_pdf_path=str(pdf),
                             source_sha256=s["sha"],source_pdf_sha256=s["sha"],
                             original_pdf_native_line=line,
                             source_evidence={"native_pdf_word_boxes":bound},
                             native_pdf_source_words_unique=True,
                             independent_original_native_text_matched=True,
                             source_visual_page_previously_audited=False,
                             approval_status="AI_CANDIDATE_REVIEW_REQUIRED",
                             original_scanned_image_not_machine_readable=False,
                             item_name_visual_review_required=True,
                             unit_visual_review_required=False,
                             specification=None,tax_basis=None,supply_mode=None,price_stage=None)
                        addenda.append(candidate)
                elif "by client" in line.lower():
                    state="SOURCE_NON_PRICED_BY_CLIENT"
                    note="原文甲方处理，无印刷单价/合价，不应生成报价金额"
                else:
                    state="SOURCE_ROW_UNPARSED_REVIEW_REQUIRED"
                    note="原文行可见但当前规则未能可靠分列，仍需核验"
                records.append(dict(source_id="F0077",page=n,ordinal=num,
                                    state=state,printed_line=line,
                                    note=note))
    got={(x["source_pdf_page"],x["printed_ordinal"]) for x in addenda}
    byclient={(x["page"],x["ordinal"]) for x in records if x["state"]=="SOURCE_NON_PRICED_BY_CLIENT"}
    if got!=EXPECTED_MISSING or byclient!=EXPECTED_BYCLIENT:
        raise ValueError(f"Source row audit changed missing={got}, nonpriced={byclient}")
    totals=Counter(x["state"] for x in records)
    output=dict(version="V9_SOURCE_NATIVE_RECONCILIATION_01",
       created_utc=datetime.now(timezone.utc).isoformat(),
       source_id="F0077",source_sha256=s["sha"],
       pages=list(PAGES),source_row_state_counts=dict(totals),
       recovered_machine_native_addenda=len(addenda),
       complete_coverage_claim_for_entire_pdf=False,
       notes="Coverage only for these three selected pages, not all pages or all source PDFs",
       nonpriced_by_client=[dict(page=x["page"],ordinal=x["ordinal"],note=x["note"])
                            for x in records if x["state"]=="SOURCE_NON_PRICED_BY_CLIENT"],
       rows=records,addenda=addenda)
    OUTPUT.write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf8")
    return output

if __name__=="__main__":
    x=reconcile()
    print(json.dumps({"output":str(OUTPUT),"source_status":x["source_row_state_counts"],
                       "priced_addenda":[(r["source_pdf_page"],r["printed_ordinal"])
                                         for r in x["addenda"]]},ensure_ascii=False,indent=2))
