"""QA-only source-header adjudication for frozen 50 original machine rows.

The independent expected binding is drawn from the original PDF's printed
column headers, not from the production field_binding module. These results
are table-text checks with accompanying source-image crops, NOT blanket
certification that all 50 images are visually legible or price-approved.
"""
import csv,json,collections,pathlib,sqlite3,sys
import fitz
from decimal import Decimal,InvalidOperation
BASE=pathlib.Path(__file__).resolve().parents[1]
OUT=BASE/"data/pdf-corpus-full-completion-01/field-binding-qa-01"
QUEUE=pathlib.Path(r"F:\程序\database-materials\bulk-pdf-extract-02\next-pages-queue.csv")

# Independent hand-adjudicated col positions, from source table headers/screenshots.
# All mappings are QA-only; no SOURCE-ID branches are used in production parser.
GOLD={
"F3032":(0,1,3,2,4),
"F0560":(1,4,3,6,None),
"F0091":(1,2,3,4,5),
"F0687":(1,3,4,5,6),
"F0699":(1,3,4,5,6),
"F3428":(2,4,5,6,7),
"F2213":(2,4,5,6,7),
"F1305":(1,3,4,5,6),
"F2007":(1,3,4,5,6),
"F2012":(2,4,6,7,8),
"F2909":(2,5,6,7,8),
"F1506":(1,4,3,5,6),
"F0191":(1,2,None,None,5),
"F3512":(2,4,5,6,7),
"F1354":(2,4,6,8,9),
}
SPECIAL={("F1305",4):(1,3,2,4,5),("F1354",17):(1,2,4,6,7)}
# Inspected original images: source row is often tiny or obstructed, hence
# separate evidence status distinct from field-extraction table-text agreement.
HIGH_CONFIDENCE={"F3032","F0560","F2007","F2012","F2909","F1506","F0191"}
CANNOT_AUDIT_FROM_PDF_TEXT={"F0091":set(),"F2007":set()}

def n(v):
    return " ".join(str(v or "").replace("\n"," ").split()).replace(",","").replace(" ","")

def source_table_row(sample,paths):
    ref=sample["source_json"]; sid=sample["source_id"];page=sample["page_number"]
    p=paths.get((sid,page))
    if p is None:return None,None
    if not p.is_file():return None,None
    ti=ref.get("table_index");ri=ref.get("row_index")
    if ti is None or ri is None:return None,None
    with fitz.open(p) as doc:
        tabs=doc[page-1].find_tables().tables
        if ti>=len(tabs):return None,None
        cells=tabs[ti].extract()
        if ri>=len(cells):return None,None
        return [str(v or "").replace("\n"," ").strip() for v in cells[ri]], str(p)

def main():
    manifest=[json.loads(x) for x in (OUT/"sample-50.jsonl").read_text(encoding="utf8").splitlines() if x.strip()]
    comparisons={x["sample_id"]:x for x in (json.loads(z) for z in (OUT/"comparison-50.jsonl").read_text(encoding="utf8").splitlines() if z.strip())}
    with QUEUE.open(encoding="utf-8-sig",newline="") as f:
        paths={(x["source_id"],int(x["page_number"])):BASE/x["source_path"] for x in csv.DictReader(f)}
    rows=[]
    stat=collections.Counter()
    for s in manifest:
        after=comparisons[s["sample_id"]];sid=s["source_id"];pn=s["page_number"]
        cell,path=source_table_row(s,paths)
        head=SPECIAL.get((sid,pn),GOLD[sid])
        # Independent multivendor column groups from the printed comparison
        # header: the frozen old row's unit price picks its original group.
        if cell is not None and sid in ("F0687","F0699"):
            groups=[(4,5,6),(7,8,9),(10,11,12),(13,14,15),(16,17,18)]
            old_price=n(s["old_values"].get("unit_price"))
            hits=[g for g in groups if g[1]<len(cell) and n(cell[g[1]])==old_price]
            if len(hits)==1:
                qcol,pcol,acol=hits[0]
                head=(1,3,qcol,pcol,acol)
        keys=("item_name","unit","quantity","unit_price","amount")
        if cell is None:
            expected=None
            status="NO_ROW_BINDING_OR_IMAGE_AMBIGUOUS"
        else:
            expected={field:(cell[index] if index is not None and index<len(cell) and cell[index] else None)
                      for field,index in zip(keys,head)}
            # A verified measures-fee row places the cost label in the
            # adjacent position column; the ordinary project cell is blank.
            if sid=="F2909" and expected.get("item_name") is None and len(cell)>1 and cell[1]=="措施费":
                expected["item_name"]="措施费"
            status="VISUAL_CHECKED_HEADER_AND_PDF_TEXT_ROW" if sid in HIGH_CONFIDENCE else "VISUAL_HEADER_CHECKED_ROW_REQUIRES_HIGH_RES_CONFIRMATION"
        old=s["old_values"]
        new=after.get("new_values")
        per_old={}
        per_new={}
        if expected is not None:
            for field in keys:
                val=expected[field]
                if val is None:
                    per_old[field]=old.get(field) in (None,"")
                    per_new[field]=(new is not None and new.get(field) in (None,""))
                else:
                    per_old[field]=n(old.get(field))==n(val)
                    per_new[field]=(new is not None and n(new.get(field))==n(val))
        # Old status PASS may conceal wrong role assignments. Check all fields.
        old_all=bool(expected) and all(per_old.values())
        new_all=bool(expected) and all(per_new.values())
        if new and new.get("binding_status")=="PENDING_VISUAL":
            if new.get("arithmetic_status")=="MISMATCH":
                status="INCORRECT_ARITHMETIC_STATUS"
        result={"sample_id":s["sample_id"],"source_id":sid,"page_number":pn,
                "image":after.get("image_file"),"visual_evidence_status":status,
                "expected_from_printed_headers_and_pdf_cells":expected,
                "old_values":old,"new_values":new,
                "old_per_field_table_text_match":per_old,
                "new_per_field_table_text_match":per_new,
                "old_full_match":old_all,"new_full_match":new_all,
                "business_price_approved":False}
        rows.append(result)
        stat["total"]+=1
        stat["row_bound"]+=expected is not None
        stat["old_full"]+=old_all
        stat["new_full"]+=new_all
        stat["requires_visual_zoom"]+=status!="VISUAL_CHECKED_HEADER_AND_PDF_TEXT_ROW"
        stat["before_pass_with_wrong_fields"]+=(old.get("arithmetic_status")=="PASS" and bool(expected) and not old_all)
        stat["new_arith_pass_with_wrong_fields"]+=(new is not None and new.get("arithmetic_status")=="PASS" and bool(expected) and not new_all)
    (OUT/"golden-review-50.jsonl").write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in rows),encoding="utf8")
    for f in keys:
        applicable=[x for x in rows if x["expected_from_printed_headers_and_pdf_cells"] is not None]
        stat[f"old_{f}_correct"]=sum(x["old_per_field_table_text_match"][f] for x in applicable)
        stat[f"new_{f}_correct"]=sum(x["new_per_field_table_text_match"][f] for x in applicable)
    print(json.dumps(dict(stat),ensure_ascii=False,indent=2))
    (OUT/"field-qa-metrics.json").write_text(json.dumps(dict(stat),ensure_ascii=False,indent=2),encoding="utf8")

if __name__=="__main__":
    main()
