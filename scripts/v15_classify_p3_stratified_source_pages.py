"""V15 P3 sample: document-type-aware review of ALL independent v6 text.

Distinguish tender total, contract lump-sum, insurance/legal numbers, from
itemized BOQ quantity + unit price + line amount. Keeps all 16 sampled
pages and raw OCR evidence; does not claim source visual ground truth.
"""
from __future__ import annotations
import json,csv,re
from collections import defaultdict,Counter
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/quality-precision-20261019"
PATH=QA/"v15-independent-64-blind-source-pages"
JOURNAL=PATH/"v15-P3-all-detected-source-regions-ppocrv6-readback.jsonl"
OUT=PATH/"v15-16-P3-page-type-and-false-negative-alerts.csv"
def csvsave(p,rows):
    tmp=p.with_suffix(".tmp")
    with tmp.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    tmp.replace(p)
def run():
    a=[json.loads(s) for s in JOURNAL.read_text("utf8").splitlines() if s.strip()]
    groups=defaultdict(list)
    for r in a:groups[(r["source_sha"],int(r["page"]),r["source_id"])].append(r)
    if len(groups)!=16 or len(a)!=406:raise ValueError("16 sampled P3 pages OCR must be complete")
    results=[];totals=Counter()
    for (sha,page,sid),listings in sorted(groups.items(),key=lambda x:x[0][2]):
        terms=[r["V6_second_text"] for r in listings if r["V6_rec_confidence"]>=.85]
        joined="\n".join(terms)
        quote=any("投标总价" in x for x in terms)
        contract=any(x for x in terms if re.search(r"合同总价款|价税合计总金额|服务价格为",x))
        insurance=any(x for x in terms if re.search(r"保[险險]金额|每次事故赔偿|保险人|保险合同|免赔额",x))
        boqh=[bool(re.search(p,x,re.I)) for p in ("数量|工程量|Qty|Quantity","综合单价|单价|Unit\\s*Price|Rate","合价|复价|Line\\s*Amount") for x in []]
        # Distinct header tokens, not contract prose containing unrelated words.
        qty=any(re.fullmatch(r"\s*(?:数量|工程量|Qty|Quantity)\s*",s,re.I) for s in terms)
        rate=any(re.fullmatch(r"\s*(?:综合单价|单价|Unit\s*Price|Rate)\s*",s,re.I) for s in terms)
        amount=any(re.fullmatch(r"\s*(?:合价|金额|Line\s*Amount)\s*",s,re.I) for s in terms)
        if qty and rate and amount:
            category="P3_INDEPENDENT_BOQ_THREE_COLUMN_HEADERS_REQUIRE_SOURCE_IMAGE_REVIEW"
        elif quote:
            category="P3_TENDER_TOTAL_DOCUMENT_NOT_ITEMIZED_BOQ_EVIDENCE"
        elif contract:
            category="P3_CONTRACT_TOTAL_OR_SERVICE_LUMP_SUM_NOT_UNIT_PRICE"
        elif insurance:
            category="P3_INSURANCE_OR_LEGAL_PRICE_WORDS_NOT_BOQ_LINE"
        else:
            category="P3_NO_STRONG_ITEMIZED_BOQ_HEADERS_FROM_FULL_V6_TEXT"
        totals[category]+=1
        results.append(dict(source_id=sid,source_pdf_page=page,source_SHA=sha,
             P3_random_sample_page_OCRv6_regions=len(listings),
             independent_v6_price_signal_class=category,
             v6_standalone_quantity_header_found=qty,
             v6_standalone_rate_header_found=rate,
             v6_standalone_amount_header_found=amount,
             tender_total_in_text=quote,contract_lump_sum_in_text=bool(contract),
             insurance_terms_in_text=insurance,
             examples_of_price_related_source_text=" / ".join(s[:115] for s in terms
                  if re.search(r"投标总价|服务价格|合同总价|价税合计|金额|合价|单价|数量|工程量",s))[:750],
             source_page_printed_line_count_independently_known=False,
             source_type_human_or_authoritative_verified=False,
             source_fully_absent_of_price_rows_NOT_CERTIFIED=True,
             formal_pricing_library_eligible=False))
    csvsave(OUT,results)
    result=dict(utc=datetime.now(timezone.utc).isoformat(),
      random_P3_page_samples=16,
      independent_full_v6_region_texts=406,
      page_type_machine_risk_summary=dict(totals),
      suspicious_real_Boq_headers_in_this_sample=totals["P3_INDEPENDENT_BOQ_THREE_COLUMN_HEADERS_REQUIRE_SOURCE_IMAGE_REVIEW"],
      no_human_source_truth_accepted=True,
      no_inference_that_P3_10k_pages_are_all_nonprice=True,
      no_price_registry_or_V9_modifications=True)
    (PATH/"v15-P3-blind-source-classification-summary.json").write_text(
        json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=="__main__":run()
