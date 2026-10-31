"""Independent QA sampling and reproducible source-backed comparisons.

This tool does NOT assert visual review. It freezes old machine rows, compares
the new parser with source PDF table cells, and prepares original-image clips.
The separate visual decision must be recorded by a reviewer.
"""
from __future__ import annotations
import csv, hashlib, io, json, random, re, sqlite3, sys
from collections import Counter
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import fitz

ROOT=Path(__file__).resolve().parents[1]
INPUT=ROOT / "data/pdf-corpus-full-completion-01/batch-runner-100-01/drafts.sqlite3"
OUT=ROOT / "data/pdf-corpus-full-completion-01/field-binding-qa-01"
QUEUE=Path(r"F:\程序\database-materials\bulk-pdf-extract-02\next-pages-queue.csv")
from pdf_field_binding import records_for_table, clean, number

# Defined before viewing individual outputs: diversity of source + arithmetic status.
QUOTAS={"F3032":2,"F0560":3,"F0091":3,"F0687":5,"F0699":3,
        "F3428":4,"F2213":4,"F1305":4,"F2007":3,"F2012":3,
        "F2909":3,"F1506":3,"F0191":3,"F3512":4,"F1354":3}
SEED=20261011


def load_rows():
    db=sqlite3.connect(f"file:{INPUT}?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    rows=[dict(r) for r in db.execute("select * from machine_row_drafts")]
    db.close()
    return rows


def freeze_sample():
    OUT.mkdir(parents=True,exist_ok=True)
    p=OUT/"sample-50.jsonl"
    if p.exists():
        v=[json.loads(x) for x in p.read_text(encoding="utf8").splitlines() if x.strip()]
        if len(v)!=50: raise AssertionError(f"bad existing manifest size {len(v)}")
        return v
    rng=random.Random(SEED)
    rows=load_rows()
    picked=[]
    for sid,quota in QUOTAS.items():
        pool=[x for x in rows if x["source_id"]==sid]
        if len(pool)<quota: raise AssertionError(f"{sid} too few {len(pool)}")
        buckets={}
        for row in pool:
            buckets.setdefault(row["arithmetic_status"],[]).append(row)
        for v in buckets.values():rng.shuffle(v)
        chosen=[]
        while len(chosen)<quota:
            nonempty=[key for key,v in sorted(buckets.items()) if v]
            if not nonempty:break
            for key in nonempty:
                if len(chosen)==quota:break
                chosen.append(buckets[key].pop())
        picked.extend(chosen)
    assert len(picked)==50
    frozen=[]
    for i,r in enumerate(picked,1):
        frozen.append({"sample_id":f"QA{i:03d}","draft_id":r["draft_id"],
                       "source_id":r["source_id"],"source_sha256":r["source_sha256"],
                       "page_number":r["page_number"],
                       "old_values":{k:r[k] for k in ("item_name","project_feature","unit","quantity","unit_price","amount","arithmetic_status")},
                       "source_json":json.loads(r["source_json"])})
    p.write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in frozen),encoding="utf8")
    return frozen


def page_paths():
    with QUEUE.open(encoding="utf-8-sig",newline="") as f:
        rows=list(csv.DictReader(f))
    return {(r["source_id"],int(r["page_number"])): ROOT/r["source_path"] for r in rows}


def extract_current(sample,path):
    page_no=sample["page_number"]
    old=sample["source_json"]
    with fitz.open(path) as doc:
        p=doc[page_no-1];ts=p.find_tables().tables
        ti=old.get("table_index")
        ri=old.get("row_index")
        if ti is not None and isinstance(ri,int) and ti<len(ts):
            table=ts[ti]
            result,_=records_for_table(table.extract(),table_index=ti,bbox=list(table.bbox))
            matching=[x for x in result if x["row_index"]==ri]
            if matching:
                # Choose the candidate with nearest matching old price, if comparative.
                old_price=clean(sample["old_values"].get("unit_price"))
                priced=[x for x in matching if clean(x.get("unit_price"))==old_price]
                return (priced or matching)[0],table
            return None,table
        return None,ts[0] if ts else None


def row_image(sample,path,tab):
    old=sample["source_json"]
    pn=sample["page_number"]
    with fitz.open(path) as doc:
        pg=doc[pn-1]
        if tab is not None:
            headbbox=fitz.Rect(tab.bbox)
            h=tab.rows
            lo=old.get("row_index")
            if isinstance(lo,int) and lo<len(h):
                row_bbox=fitz.Rect(h[lo].bbox)
            else:
                row_bbox=headbbox
            header_clip=fitz.Rect(headbbox.x0,max(0,headbbox.y0-5),headbbox.x1,min(headbbox.y1,headbbox.y0+95))
        else:
            rawbox=old.get("bbox")
            row_bbox=fitz.Rect(rawbox) if isinstance(rawbox,list) and len(rawbox)==4 else pg.rect
            header_clip=fitz.Rect(pg.rect.x0,pg.rect.y0,pg.rect.x1,min(pg.rect.y1,200))
        row_clip=fitz.Rect(max(0,row_bbox.x0-4),max(0,row_bbox.y0-10),
                           min(pg.rect.x1,row_bbox.x1+4),min(pg.rect.y1,row_bbox.y1+10))
        if row_clip.is_empty:row_clip=pg.rect
        images=[]
        for clip in (header_clip,row_clip):
            pix=pg.get_pixmap(matrix=fitz.Matrix(1.6,1.6),clip=clip,alpha=False)
            images.append(Image.frombytes("RGB",(pix.width,pix.height),pix.samples))
        width=1150
        imgs=[]
        for im in images:
            factor=min(1,width/im.width)
            imgs.append(im.resize((round(im.width*factor),round(im.height*factor)),Image.Resampling.LANCZOS))
        height=sum(x.height for x in imgs)+20
        dst=Image.new("RGB",(width,height),"white")
        yy=0
        for im in imgs:dst.paste(im,(0,yy));yy+=im.height+10
        return dst


def main():
    v=freeze_sample()
    paths=page_paths()
    result=[]
    for s in v:
        pdf=paths.get((s["source_id"],s["page_number"]))
        if pdf is None or not pdf.is_file():
            result.append({"sample_id":s["sample_id"],"error":"SOURCE_NOT_FOUND"});continue
        h=hashlib.sha256(pdf.read_bytes()).hexdigest()
        if h != s["source_sha256"]:
            result.append({"sample_id":s["sample_id"],"error":"SHA_MISMATCH"});continue
        current,tab=extract_current(s,pdf)
        label=s["sample_id"]+"-"+s["source_id"]+"-p"+str(s["page_number"])
        img=row_image(s,pdf,tab)
        img.save(OUT/(label+".jpg"),format="JPEG",quality=70,optimize=True)
        result.append({"sample_id":s["sample_id"],"source_id":s["source_id"],
                       "page_number":s["page_number"],"draft_id":s["draft_id"],
                       "old_values":s["old_values"],
                       "new_values":({k:current[k] for k in ("item_name","project_feature","unit","quantity","unit_price","amount","arithmetic_status","binding_status","vendor_or_stage")}
                                     if current is not None else None),
                       "new_evidence":current["evidence"] if current is not None else None,
                       "image_file":label+".jpg",
                       "visual_review":"NOT_YET_REVIEWED"})
    (OUT/"comparison-50.jsonl").write_text("".join(json.dumps(x,ensure_ascii=False)+"\n" for x in result),encoding="utf8")
    counts=Counter("MATCHED_BY_TABLE" if x.get("new_values") is not None else x.get("error","REQUIRES_REVIEW")
                   for x in result)
    print(json.dumps({"seed":SEED,"sample_rows":len(result),"source_count":len(set(x["source_id"] for x in result if "source_id" in x)),
                      "comparison_status":dict(counts),"image_files":sum(bool(x.get("image_file")) for x in result)},
                     ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
