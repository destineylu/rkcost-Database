"""Source-image audit of a newly found full-page price-row omission.

F0077 page 4: visually inspect the printed PDF page; 14 price-bearing
line items in the visible crop are confirmed by source image (AI review,
NOT human engineer sign-off). Evidence is ISOLATED from the live machine DB.
"""
from __future__ import annotations
import json, sqlite3
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
import pymupdf
from run_pdf_corpus_full import ROOT, DATA, sha256, sources

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=BASE/"quality-surveillance"/"source-image-evidence"
DB=BASE/"machine-drafts.sqlite3"
ITEMS=[
("2.1","48","18.00","864.00"),
("2.2","185","25.00","4625.00"),
("2.3","88","65.00","5720.00"),
("2.4","48","10.00","480.00"),
("2.5","163","50.00","8150.00"),
("2.6","8","65.00","520.00"),
("2.7","16","300.00","4800.00"),
("2.8","1","3000.00","3000.00"),
("2.10","1","15000.00","15000.00"),
("3.1","8","3360.00","26880.00"),
("3.2","8","3360.00","26880.00"),
("3.3","8","2880.00","23040.00"),
("3.4","4","780.00","3120.00"),
("3.5","2","5600.00","11200.00"),
]

def run():
    src=next(s for s in sources().values() if "F0077" in s["aliases"])
    path=ROOT/src["rel"]
    if sha256(path)!=src["sha"]:
        raise RuntimeError("Source PDF SHA changed; abort")
    key=f"{src['sha']}:4"
    with sqlite3.connect(f"file:{DB.resolve().as_posix()}?mode=ro",uri=True,timeout=30) as c:
        cp=c.execute("select status,draft_count,method from machine_page_checkpoint where page_key=?",(key,)).fetchone()
        rows=c.execute("select count(*) from machine_row_drafts where page_key=?",(key,)).fetchone()[0]
    if not cp or rows!=0 or cp[1]!=0:
        raise RuntimeError("Source/DB mismatch: reassess evidence instead of overwriting")
    evidence=[]
    for ordinal,quantity,price,amount in ITEMS:
        expected=Decimal(quantity)*Decimal(price)
        valid=(abs(expected-Decimal(amount))<=Decimal("0.01"))
        if not valid:raise RuntimeError("Visual source numbers inconsistent: "+ordinal)
        evidence.append(dict(printed_item_number=ordinal,quantity=quantity,
                             unit_price=price,printed_amount=amount,
                             arithmetic_check="PASS",
                             item_name_and_unit_require_independent_transcription=True))
    OUT.mkdir(parents=True,exist_ok=True)
    with pymupdf.open(path) as doc:
        p=doc[3]
        crop=pymupdf.Rect(25,180,p.rect.width-20,min(800,p.rect.height-20))
        pix=p.get_pixmap(matrix=pymupdf.Matrix(1.6,1.6),clip=crop,alpha=False)
        image=OUT/"F0077-page04-source-crop.jpg"
        pix.save(str(image),jpg_quality=83)
    manifest=dict(
        audited_utc=datetime.now(timezone.utc).isoformat(),
        source_id="F0077",page_number=4,
        source_pdf=str(path),source_sha256=src["sha"],
        checkpoint_key=key,machine_page_status=cp[0],
        machine_draft_rows=rows,
        observed_source_price_rows_in_cropped_area=len(evidence),
        full_page_rows_not_counted=True,
        excluded_nonprice_item="2.9 By Client",
        excluded_summary_rows=True,
        source_render_crop_pdf_points=list(crop),
        source_crop_image=str(image),
        source_crop_sha256=sha256(image),
        evidence_review_type="AI_INSPECTED_SOURCE_IMAGE_AND_PRINTED_ARITHMETIC",
        independent_engineer_signed_off=False,
        no_machine_result_overwritten=True,
        prices_not_published=True,
        source_visual_line_items=evidence)
    dest=OUT/"F0077-page04-confirmed-missing-rows.json"
    dest.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(dict(source="F0077-p4",machine_rows=rows,
                          visually_confirmed_rows_in_crop=len(evidence),
                          source_sha256=src["sha"],out=str(dest)),
                     ensure_ascii=False,indent=2))
if __name__=="__main__":
    run()
