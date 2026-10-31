"""High-resolution visual slices for the unresolved 30/50 original-PDF QA rows."""
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
import csv,json,io,fitz
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"data/pdf-corpus-full-completion-01/field-binding-qa-01"
with open(r"F:\程序\database-materials\bulk-pdf-extract-02\next-pages-queue.csv",encoding="utf-8-sig",newline="") as f:
    paths={(r["source_id"],int(r["page_number"])):ROOT/r["source_path"] for r in csv.DictReader(f)}
rows=[json.loads(x) for x in (OUT/"golden-review-50.jsonl").read_text(encoding="utf8").splitlines() if x.strip()]
comparisons={r["sample_id"]:r for r in (json.loads(x) for x in (OUT/"comparison-50.jsonl").read_text(encoding="utf8").splitlines() if x.strip())}
def draw_slice(page,rect,scale=3.3,maxwidth=950):
    rect=fitz.Rect(rect)
    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=rect,alpha=False)
    im=Image.frombytes("RGB",(pix.width,pix.height),pix.samples)
    if im.width>maxwidth:im=im.resize((maxwidth,round(im.height*maxwidth/im.width)))
    return im
for qa in rows:
    if qa["visual_evidence_status"]=="VISUAL_CHECKED_HEADER_AND_PDF_TEXT_ROW":continue
    p=paths.get((qa["source_id"],qa["page_number"]))
    if p is None or not p.exists():continue
    c=comparisons[qa["sample_id"]]
    new=c.get("new_evidence")
    with fitz.open(p) as d:
        page=d[qa["page_number"]-1]
        if new and new.get("table_index") is not None:
            table=page.find_tables().tables[new["table_index"]]
            ri=new["row_index"]
            if ri>=len(table.rows):continue
            cells=table.rows[ri].cells
            b=new["column_binding"]
            left_idxs=[b.get("item_name"),b.get("project_feature"),b.get("unit")]
            right_idxs=[b.get("quantity"),b.get("unit_price"),b.get("amount")]
            panels=[]
            for ids in [left_idxs,right_idxs]:
                ids=[i for i in ids if isinstance(i,int) and i<len(cells) and cells[i] is not None]
                if not ids:continue
                x0=min(cells[i][0] for i in ids)
                x1=max(cells[i][2] for i in ids)
                # Context title may sit just left of the quantity header.
                if ids==right_idxs:
                    x0=max(table.bbox[0],x0-23)
                y0=max(0,table.bbox[1]-2)
                # First 3-4 physical rows contain titles and multi-level headers.
                hend=min(len(table.rows)-1,max(new["header_rows"])+1)
                yhead=min(table.rows[hend].bbox[3],y0+98)
                rbox=table.rows[ri].bbox
                panels.append(draw_slice(page,(x0,y0,x1,yhead)))
                panels.append(draw_slice(page,(x0,max(y0,rbox[1]-6),x1,min(page.rect.y1,rbox[3]+6))))
        else:
            old=c["old_values"];source=json.loads(next(x for x in (OUT/"sample-50.jsonl").read_text(encoding="utf8").splitlines() if json.loads(x)["sample_id"]==qa["sample_id"]))["source_json"]
            bb=source.get("bbox")
            if bb and len(bb)==4:
                box=fitz.Rect(bb)
                panels=[draw_slice(page,(max(0,box.x0-80),max(0,box.y0-60),min(page.rect.x1,box.x1+80),min(page.rect.y1,box.y1+80)))]
            else:continue
    if not panels:continue
    width=max(im.width for im in panels)
    height=sum(im.height+8 for im in panels)+25
    canvas=Image.new("RGB",(width,height),"white")
    draw=ImageDraw.Draw(canvas);draw.text((8,4),qa["sample_id"]+" / "+qa["source_id"]+" / p"+str(qa["page_number"]),(0,0,0))
    y=25
    for im in panels:canvas.paste(im,(0,y));y+=im.height+8
    canvas.save(OUT/("zoom-"+qa["sample_id"]+".jpg"),quality=50,optimize=True)
print("created",len(list(OUT.glob("zoom-QA*.jpg"))),"high-res crops")
