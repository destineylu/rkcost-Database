"""Reconcile previously unscanned F0077 original PDF pages 5,7,8,9.

Native-PDF-only source candidates; do not confuse tax and discounts with
priced BOQ rows. Fail closed if any positive printed line lacks source
geometry or Qty*Rate=Amount. This evidence is a new isolated addendum,
not a human approval or a change to the live machine OCR database.
"""
from __future__ import annotations
from collections import Counter
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import json,re,sys
import pymupdf

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_pdf_corpus_full import sources,ROOT,sha256
from backend.workbench import v9_queue_store as store

PAGES=(5,7,8,9)
ORD=re.compile(r"^\s*(\d{1,2}\.\d{1,3})\s+")
PRICE=re.compile(
 r"^\s*(\d{1,2}\.\d{1,3})\s+(.+?)\s{2,}"
 r"(\d+(?:\.\d+)?)\s+(Sum|Job|Sm|Nos|Pics|Pic|Lm|Times|Points|Circuit)\s+"
 r"([\d,]+\.\d{2})\s+([\d,]+\.\d{2})(?:\s|$)",re.I)
EXPECTED_PRICED={5:11,7:11,8:7,9:5}
EXPECTED_ADJUSTMENTS={(8,"1.0","DISCOUNT"),(9,"1.0","VAT_TAX")}
OUT=store.SOURCE/"f0077-remaining-pages-native-priced-reconciliation.json"

def dec(s):
    return Decimal(str(s).replace(",",""))

def printed_boxes(pg,ordinal,qty,unit,rate,amount):
    words=pg.get_text("words",sort=True)
    anchors=[w for w in words if w[4]==ordinal and 55<w[0]<95]
    specs=(("quantity",qty,270,295),("unit",unit,295,326),
           ("unit_price",rate,317,356),("amount",amount,355,416))
    candidates=[]
    for a in anchors:
        cy=(a[1]+a[3])/2
        near=[w for w in words if abs((w[1]+w[3])/2-cy)<=5.5]
        found={}
        for role,text,lo,hi in specs:
            matches=[w for w in near if w[4]==text and lo<=w[0]<hi]
            if len(matches)!=1:break
            w=matches[0]
            found[role]={"raw":w[4],"bbox":[round(float(x),3) for x in w[:4]]}
        if len(found)==len(specs):
            found["printed_ordinal"]={"raw":ordinal,
                       "bbox":[round(float(x),3) for x in a[:4]]}
            candidates.append((cy,found))
    if len(candidates)!=1:
        raise ValueError(f"Ambiguous source row boxes for {ordinal}: {len(candidates)}")
    return candidates[0]

def inspect_remaining():
    src=next(x for x in sources().values() if "F0077" in x["aliases"])
    filename=ROOT/src["rel"]
    if sha256(filename)!=src["sha"]:raise ValueError("Original F0077 PDF sha invalid")
    rows=[];addenda=[]
    with pymupdf.open(filename) as doc:
        if len(doc)!=9:raise ValueError("F0077 original length changed")
        for page_no in PAGES:
            page=doc[page_no-1]
            ordinal_set=set()
            for line in page.get_text("text",sort=True).splitlines():
                m=ORD.match(line)
                if not m:continue
                ordinal=m.group(1)
                match=PRICE.match(line)
                if "special discount" in line.lower():
                    classification="FINANCIAL_ADJUSTMENT_DISCOUNT"
                elif "vat tax" in line.lower():
                    classification="FINANCIAL_ADJUSTMENT_VAT_TAX"
                elif match:
                    classification="PRICED_SOURCE_LINE"
                elif ordinal.endswith(".0"):
                    classification="SECTION_HEADING_NO_PRICE"
                else:
                    classification="UNPRICED_OR_UNPARSED_REVIEW"
                record=dict(source_id="F0077",page=page_no,ordinal=ordinal,
                            class_name=classification,printed_line=line)
                if match and classification=="PRICED_SOURCE_LINE":
                    no,name,q,unit,rate,amount=match.groups()
                    if no in ordinal_set:raise ValueError("Repeated priced identifier "+str((page_no,no)))
                    ordinal_set.add(no)
                    if abs(dec(q)*dec(rate)-dec(amount))>Decimal(".01"):
                        raise ValueError("Arithmetic mismatch "+str((page_no,no)))
                    cy,boxes=printed_boxes(page,no,q,unit,rate,amount)
                    record["printed_y"]=round(cy,3)
                    addenda.append(dict(
                        version="V9_SOURCE_NATIVE_ADDITIONAL_PAGE_01",
                        source_id="F0077",source_pdf_page=page_no,printed_ordinal=no,
                        item_name=name.strip(),quantity=q,unit=unit,
                        unit_price=rate,amount=amount,source_pdf_path=str(filename),
                        source_sha256=src["sha"],source_pdf_sha256=src["sha"],
                        original_pdf_native_line=line,
                        source_evidence={"native_pdf_word_boxes":boxes,
                                         "printed_baseline_y":round(cy,3)},
                        independent_original_native_text_matched=True,
                        native_pdf_source_words_unique=True,
                        original_scanned_image_not_machine_readable=False,
                        item_name_visual_review_required=True,
                        unit_visual_review_required=False,
                        approval_status="AI_CANDIDATE_REVIEW_REQUIRED",
                        tax_basis=None,price_stage=None,supply_mode=None,
                        specification=None))
                rows.append(record)
    bypage=Counter(r["source_pdf_page"] for r in addenda)
    if dict(bypage)!=EXPECTED_PRICED:
        raise ValueError("Expected source-priced count changed "+str(dict(bypage)))
    adjustments={(r["page"],r["ordinal"],"DISCOUNT" if "DISCOUNT" in r["class_name"] else "VAT_TAX")
                 for r in rows if "FINANCIAL_ADJUSTMENT" in r["class_name"]}
    if adjustments!=EXPECTED_ADJUSTMENTS:
        raise ValueError("Tax or discount evidence changed "+str(adjustments))
    if len({(r["source_pdf_page"],r["printed_ordinal"]) for r in addenda})!=len(addenda):
        raise ValueError("Duplicate priced row identities")
    result=dict(version="V9_SOURCE_NATIVE_ADDITIONAL_PAGE_01",
        source_id="F0077",source_sha256=src["sha"],
        generated_utc=datetime.now(timezone.utc).isoformat(),
        pages=list(PAGES), priced_counts=dict(bypage),
        total_addenda=len(addenda), excluded_tax_discount_count=len(adjustments),
        contains_provisional_candidates=True,
        does_not_mean_human_or_formal_price_approval=True,
        source_coverage_only_for_listed_pages=True,
        source_adjustments=[r for r in rows if "FINANCIAL_ADJUSTMENT" in r["class_name"]],
        rows=rows,addenda=addenda)
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    return result

if __name__=="__main__":
    r=inspect_remaining()
    print(json.dumps(dict(output=str(OUT),addenda=r["total_addenda"],
       by_page=r["priced_counts"],
       adjustments=[(a["page"],a["ordinal"],a["class_name"]) for a in r["source_adjustments"]]),
       ensure_ascii=False,indent=2))
