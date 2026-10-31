"""V17 local read-only page-wise image evidence reviewer.

Generates one source-SHA-checked annotated JPEG per unresolved page, plus a
self-contained offline HTML index. It is NOT an approval UI: no source edits,
no user acceptance action, no V9/Registry modifications.
"""
from __future__ import annotations
import argparse,csv,hashlib,html,json
from collections import defaultdict,Counter
from datetime import datetime,timezone
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont,ImageOps

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
T=BASE/"v16-full-source-acceptance/v16-row-candidate-triage"
INPUT=T/"V17-UNRESOLVED-ROW-GEOMETRY-AND-SEMANTICS.csv"
OUT=T/"V17-ANNOTATED-UNRESOLVED-SOURCE-PAGES"
MANIFEST=T/"V17-ANNOTATED-PAGE-REVIEW-INDEX.csv"
HTML=T/"V17-离线整页候选核验台.html"
STATUS=T/"V17-ANNOTATED-PAGE-REVIEW-STATUS.json"
OUT.mkdir(parents=True,exist_ok=True)
COLORS={"quantity":(26,119,188),"unit_price":(220,119,42),
        "amount":(192,52,66),"item_name":(26,134,92),
        "unit":(120,72,156)}

def sha_file(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def font(size):
    for p in (Path("C:/Windows/Fonts/msyh.ttc"),
              Path("C:/Windows/Fonts/simhei.ttf"),
              Path("C:/Windows/Fonts/arial.ttf")):
        if p.is_file():
            try:return ImageFont.truetype(str(p),size)
            except Exception:pass
    return ImageFont.load_default()
def rect_scale(box,s,top):
    a,b,c,d=map(float,box)
    return [int(round(a*s)),int(round(b*s))+top,
            int(round(c*s)),int(round(d*s))+top]
def draw_bbox(d,bbox,s,top,color,lw=2):
    if not isinstance(bbox,(list,tuple)) or len(bbox)!=4:return
    a,b,c,e=rect_scale(bbox,s,top)
    if c<=a or e<=b:return
    d.rectangle((a,b,c,e),outline=color,width=lw)
def write_csv(p,records):
    if not records:return
    with p.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0].keys()))
        w.writeheader();w.writerows(records)
def run():
    ap=argparse.ArgumentParser()
    ap.add_argument("--max-pages",type=int,default=0,
                    help="0 means all 465 unresolved pages")
    args=ap.parse_args()
    with INPUT.open("r",encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
    grouped=defaultdict(list)
    for r in rows:grouped[(r["source_sha256"],int(r["page"]))].append(r)
    pages=sorted(grouped.items(),key=lambda x:(x[1][0]["source_id"],x[0][1]))
    existing=[];errors=[];started=datetime.now().astimezone().isoformat()
    for i,((sha,page),items) in enumerate(pages,1):
        if args.max_pages and i>args.max_pages:break
        first=items[0];source=Path(first["source_raster_path"])
        filename=sha[:20]+"-p"+str(page).zfill(5)+"-price-evidence.jpg"
        dest=OUT/filename
        meta_file=OUT/(filename+".meta.json")
        h=first["independent_raster_sha"]
        # Page annotations must be refreshed whenever the row proposals or
        # source geometry change. Cached source JPEGs alone are not enough.
        drawing_keys=("candidate_id","numeric_bbox_json",
                      "name_bbox_score_json","unit_bbox_score_json","row_y")
        payload=[{k:r.get(k,"") for k in drawing_keys} for r in
                 sorted(items,key=lambda x:x["candidate_id"])]
        candidate_digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,
                    sort_keys=True,separators=(",",":")).encode("utf8")).hexdigest()
        if not source.is_file():
            errors.append(dict(source_id=first["source_id"],page=page,error="SOURCE_IMAGE_MISSING"))
            continue
        if sha_file(source)!=h:
            errors.append(dict(source_id=first["source_id"],page=page,error="SOURCE_IMAGE_SHA_MISMATCH"))
            continue
        try:
            annotation_current=False
            if dest.is_file() and dest.stat().st_size>=1000 and meta_file.is_file():
                try:
                    meta=json.loads(meta_file.read_text("utf8"))
                    annotation_current=(meta.get("source_raster_sha256")==h
                                        and meta.get("candidate_digest")==candidate_digest)
                except (ValueError,OSError):pass
            if not annotation_current:
                with Image.open(source) as im:
                    orig=im.convert("RGB")
                    ow,oh=orig.size
                    scale=min(1.0,1450/ow,2200/oh)
                    nw,nh=max(1,round(ow*scale)),max(1,round(oh*scale))
                    pageimg=orig.resize((nw,nh),Image.Resampling.LANCZOS) if scale<1 else orig
                    banner=62
                    canvas=Image.new("RGB",(nw,nh+banner),(255,255,255))
                    canvas.paste(pageimg,(0,banner))
                    d=ImageDraw.Draw(canvas)
                    d.rectangle((0,0,nw,banner-1),fill=(244,247,251))
                    normal=font(18);small=font(14)
                    d.text((12,6),f'{first["source_id"]}  -  原PDF第{page}页 / V17候选{len(items)}条',
                           fill=(12,26,40),font=normal)
                    d.text((12,34),'蓝=工程量   橙=单价   红=合价   绿=项目名称   紫=单位 | 机器提议，非正式核准',
                           fill=(45,56,67),font=small)
                    for j,r in enumerate(sorted(items,key=lambda x:float(x["row_y"] or 0)),1):
                        try:boxes=json.loads(r.get("numeric_bbox_json") or "{}")
                        except Exception:boxes={}
                        for role in ("quantity","unit_price","amount"):
                            if role in boxes:draw_bbox(d,boxes[role],scale,banner,COLORS[role],3)
                        try:names=json.loads(r["name_bbox_score_json"])
                        except Exception:names=[]
                        for obj in names:draw_bbox(d,obj.get("bbox"),scale,banner,COLORS["item_name"],2)
                        try:units=json.loads(r["unit_bbox_score_json"])
                        except Exception:units=[]
                        for obj in units:draw_bbox(d,obj.get("bbox"),scale,banner,COLORS["unit"],2)
                        if "amount" in boxes:
                            x,y,_,_=rect_scale(boxes["amount"],scale,banner)
                            d.text((max(0,x-25),max(banner,y-19)),str(j),fill=COLORS["amount"],font=small)
                    tmp=dest.with_suffix(".tmp.jpg")
                    canvas.save(tmp,"JPEG",quality=78,optimize=True,progressive=True)
                    tmp.replace(dest)
                    temp_meta=meta_file.with_suffix(".tmp.json")
                    temp_meta.write_text(json.dumps(dict(source_raster_sha256=h,
                        candidate_digest=candidate_digest,source_id=first["source_id"],
                        page=page,candidates=len(items)),ensure_ascii=False),encoding="utf8")
                    temp_meta.replace(meta_file)
            high=sum(r["context_bind_status"]=="NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED" and
                     r["name_hint_cross_evidence"]=="NAME_HINT_INDEPENDENTLY_CONSISTENT" and
                     r["independent_gpu_numeric_status"]=="DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT" and
                     int(r["machine_drafts"])==0 and
                     r["original_candidate_category"]=="NO_EXISTING_ROW_MATCH_POSSIBLE_NEW_LINE" and
                     r["possible_multiple_price_columns"]=="False" for r in items)
            bad=sum(r["independent_gpu_numeric_status"]=="NUMERIC_OCR_UNRESOLVED_OR_CONFLICT" for r in items)
            existing.append(dict(source_id=first["source_id"],source_sha256=sha,page=page,
              candidate_rows=len(items),stronger_machine_only_candidates=high,
              weaker_machine_evidence_candidates=len(items)-high,numeric_conflict_rows=bad,
              source_raster_sha256=h,source_raster_path=str(source),
              image_annotation_path=str(dest),image_filename=filename,
              original_source_pdf_path=first["source_pdf_path"],
              source_truth_verified=False,official_price_approved=False))
        except Exception as exc:
            errors.append(dict(source_id=first["source_id"],page=page,
                               error=type(exc).__name__+":"+str(exc)[:170]))
        if i%50==0:print("V17_PAGE_VISUAL_EVIDENCE",i,"/",len(pages),
                          "generated",len(existing),"errors",len(errors),flush=True)
    write_csv(MANIFEST,existing)
    # Offline HTML uses only client textContent, never inserts source/OCR strings
    # as HTML. No external fonts, scripts, network or server are needed.
    page_data=[]
    for r in existing:
        group=grouped[(r["source_sha256"],int(r["page"]))]
        items=[]
        for c in group:
            items.append(dict(name=c["item_name_proposal"] or c["original_ocr_item_hint"],
               unit=c["unit_proposal"],quantity=c["quantity"],price=c["unit_price"],
               amount=c["printed_amount"],numeric=c["independent_gpu_numeric_status"],
               namehint=c["name_hint_cross_evidence"],scope=c["price_stage"],
               className=c["original_candidate_category"]))
        page_data.append(dict(id=r["source_id"],page=r["page"],file=r["image_filename"],
            pdf=r["original_source_pdf_path"],count=r["candidate_rows"],
            strong=r["stronger_machine_only_candidates"],
            weak=r["weaker_machine_evidence_candidates"],conflicts=r["numeric_conflict_rows"],
            items=items))
    js=json.dumps(page_data,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
    template="""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<title>V17 工程造价原图候选核验台（只读）</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
body{font-family:"Microsoft YaHei","Segoe UI",sans-serif;margin:0;background:#f5f7fa;color:#1b2938}
header{background:white;padding:20px 24px;border-bottom:1px solid #ddd;position:sticky;top:0;z-index:1}
h1{font-size:20px;margin:0 0 8px}small{color:#506079}
input{padding:10px;border:1px solid #bbb;border-radius:6px;min-width:220px}
button{padding:9px 14px;margin:6px;border:1px solid #bbb;border-radius:6px;background:white;cursor:pointer}
#container{max-width:1280px;margin:18px auto;padding:0 12px}
article{background:white;border:1px solid #ddd;border-radius:8px;margin:20px 0;padding:16px}
article img{max-width:100%;width:auto;display:block;margin:12px auto;border:1px solid #bbb}
h2{font-size:17px;margin:4px 0 10px}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #eee;padding:6px;text-align:left}
.num{font-variant-numeric:tabular-nums} .alert{color:#a52828;font-weight:bold}
details{margin-top:8px}#count{margin-left:12px;color:#445}
</style></head><body><header><h1>V17 工程造价原图候选核验台（只读）</h1>
<small>仅展示原始图像的坐标标记及机器候选。不能据此判定漏提完整性、合同价格版本或允许正式入库。</small>
<div style="margin-top:12px"><input id="search" placeholder="筛选PDF来源编号/项目名称" aria-label="筛选">
<label style="margin-left:12px"><input id="conflicts" type="checkbox" style="min-width:0">仅数字冲突页</label>
<label style="margin-left:12px"><input id="weak" type="checkbox" style="min-width:0">仅证据较弱的页面</label>
<span id="count"></span></div></header>
<main id="container"></main><div style="text-align:center"><button id="more">显示更多页面</button></div>
<script>const sourcePages=__DATA__;const base="V17-ANNOTATED-UNRESOLVED-SOURCE-PAGES/";
const $=x=>document.getElementById(x);let position=0,filtered=[];
function txt(tag,value){const node=document.createElement(tag);node.textContent=String(value??"");return node;}
function draw(page){const a=document.createElement("article");
 a.appendChild(txt("h2",page.id+" · PDF第"+page.page+"页 · 候选"+page.count+"条 · 较强机器证据"+page.strong+"条 · 待补证"+page.weak+"条"));
 const loc=txt("small","原PDF（本机）："+page.pdf);a.appendChild(loc);
 const img=document.createElement("img");img.loading="lazy";img.src=base+encodeURIComponent(page.file);img.alt=page.id+"第"+page.page+"页源图文字框标记";a.appendChild(img);
 const details=document.createElement("details"),sum=txt("summary","展开本页"+page.items.length+"条机器候选");
 details.appendChild(sum);const t=document.createElement("table");
 const head=document.createElement("tr");
 for(const s of ["项目名称线索","单位","工程量","单价","合价","机器状态"]){head.appendChild(txt("th",s));}
 t.appendChild(head);
 for(const r of page.items){const tr=document.createElement("tr");
 for(const v of [r.name,r.unit,r.quantity,r.price,r.amount,
    r.numeric==="NUMERIC_OCR_UNRESOLVED_OR_CONFLICT"?"数字待复核":r.namehint==="NAME_HINT_INDEPENDENTLY_CONSISTENT"?"名称线索一致":"名称待复核"])
   tr.appendChild(txt("td",v));
 t.appendChild(tr);}details.appendChild(t);a.appendChild(details);return a;}
function refresh(){let q=$("search").value.trim().toLowerCase();let only=$("conflicts").checked;
 let weakOnly=$("weak").checked;
 filtered=sourcePages.filter(p=>(!only||p.conflicts>0)&&(!weakOnly||p.weak>0)&&(!q||p.id.toLowerCase().includes(q)||p.items.some(r=>r.name.toLowerCase().includes(q))));
 position=0;$("container").replaceChildren();more();}
function more(){let next=Math.min(filtered.length,position+20);let batch=document.createDocumentFragment();
 for(let i=position;i<next;i++)batch.appendChild(draw(filtered[i]));
 $("container").appendChild(batch);position=next;$("count").textContent="当前显示"+position+"/"+filtered.length+"页";
 $("more").hidden=position>=filtered.length;}
$("search").addEventListener("input",refresh);$("conflicts").addEventListener("change",refresh);
$("weak").addEventListener("change",refresh);
$("more").addEventListener("click",more);refresh();</script></body></html>"""
    HTML.write_text(template.replace("__DATA__",js),encoding="utf8")
    summary=dict(as_of=datetime.now().astimezone().isoformat(),pages_total=len(pages),
      pages_annotated=len(existing),errors=len(errors),error_examples=errors[:15],
      candidate_rows_total=len(rows),user_facing_read_only=True,
      source_raster_SHA_verified_pages=len(existing),all_original_PDFs_unchanged=True,
      no_official_price_approval=True,view_file=str(HTML),index_csv=str(MANIFEST),
      images_dir=str(OUT),starting_at=started)
    STATUS.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
    print("V17_ANNOTATED_PAGE_REVIEW_SUMMARY",json.dumps(summary,ensure_ascii=False,indent=2),flush=True)
if __name__=="__main__":run()
