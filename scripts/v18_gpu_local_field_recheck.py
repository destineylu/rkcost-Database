"""GPU region-only OCR for V18 unresolved 317 records; read-only source, checkpointed."""
from __future__ import annotations
import csv,json,hashlib,sqlite3,os,time,argparse
from pathlib import Path
from collections import Counter
import numpy as np
from PIL import Image
import paddle
from paddlex import create_predictor
ROOT=Path(__file__).resolve().parents[1]
V16=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
V18=V16/'v18-targeted-semantic-repair'
SOURCE=V18/'V18-UNRESOLVED-FOCUSED-EVIDENCE.csv'
SEM=V16/'v17-semantic-field-gate/V17-1609-SEMANTIC-FIELD-REGISTER.csv'
TRIAGE=V16/'v16-row-candidate-triage/V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv'
OUT=V16/'v18-gpu-local-field-recheck';OUT.mkdir(parents=True,exist_ok=True)
DB=OUT/'local-field-ocr-checkpoints.sqlite3'
def load(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return {r['candidate_id']:r for r in csv.DictReader(f)}
def sha(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
 return h.hexdigest()
def setup(con):
 con.execute('PRAGMA journal_mode=WAL');con.execute('PRAGMA busy_timeout=30000')
 con.execute('''CREATE TABLE IF NOT EXISTS crop_results(candidate_id TEXT PRIMARY KEY,source_id TEXT,page INTEGER,
 status TEXT NOT NULL,crop_box TEXT,region_predictions TEXT NOT NULL DEFAULT '[]',source_raster_sha TEXT,
 error TEXT NOT NULL DEFAULT '',checked_utc TEXT)''')
 con.commit()
def main():
 args=argparse.ArgumentParser()
 args.add_argument('--max-minutes',type=float,default=5)
 args.add_argument('--max-items',type=int,default=0)
 a=args.parse_args()
 unresolved=load(SOURCE);semantic=load(SEM);original=load(TRIAGE)
 assert len(unresolved)==317
 con=sqlite3.connect(DB);setup(con)
 pending=[cid for cid in unresolved if not con.execute('SELECT 1 FROM crop_results WHERE candidate_id=? AND status="DONE"',(cid,)).fetchone()]
 if not pending:
  print('V18_REGION_OCR_ALREADY_COMPLETE');export(con);return
 if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:raise RuntimeError('CUDA GPU not available; no fallback full OCR')
 paddle.set_device('gpu:0')
 det=create_predictor(model_name='PP-OCRv5_server_det',model_dir=str(Path.home()/'.paddlex/official_models/PP-OCRv5_server_det'),device='gpu:0')
 rec=create_predictor(model_name='PP-OCRv5_server_rec',model_dir=str(Path.home()/'.paddlex/official_models/PP-OCRv5_server_rec'),device='gpu:0')
 start=time.monotonic();counts=Counter();cache={}
 for index,cid in enumerate(pending):
  if a.max_items and index>=a.max_items:break
  if time.monotonic()-start>a.max_minutes*60:break
  s=semantic[cid];o=original[cid];key=(o['source_sha256'],int(o['page']))
  status='DONE';error='';data=[];rect=[];source_hash=''
  try:
   raster=Path(o['source_raster_path']);assert raster.is_file()
   if key not in cache:cache[key]=sha(raster)
   source_hash=cache[key]
   if source_hash.lower()!=o['independent_raster_sha'].lower():raise RuntimeError('SOURCE_RASTER_HASH_MISMATCH')
   boxes=json.loads(o['numeric_box_json']);q=boxes['quantity']
   with Image.open(raster) as im:
    width,height=im.size
    cy=(float(q[1])+float(q[3]))/2
    x0=max(0,int(float(q[0])-620));x1=min(width,int(float(q[0])-5))
    y0=max(0,int(cy-48));y1=min(height,int(cy+49))
    if x1<=x0 or y1<=y0:raise RuntimeError('INVALID_CROP')
    rect=[x0,y0,x1,y1]
    cr=im.crop(tuple(rect)).convert('RGB')
    preds=list(det.predict(input=np.asarray(cr)))
    obj=preds[0].json.get('res',preds[0].json)
    polys=obj.get('dt_polys',[]);scores=obj.get('dt_scores',[])
    if len(polys)!=len(scores):raise RuntimeError('DETECTION_OUTPUT_MISMATCH')
    for poly,score in zip(polys,scores):
     pts=poly.tolist() if hasattr(poly,'tolist') else poly
     xx=[float(z[0]) for z in pts];yy=[float(z[1]) for z in pts]
     lx=max(0,int(min(xx))-2);rx=min(cr.width,int(max(xx))+3)
     ty=max(0,int(min(yy))-2);by=min(cr.height,int(max(yy))+3)
     if rx-lx<3 or by-ty<3:continue
     region=cr.crop((lx,ty,rx,by))
     region=region.resize((max(20,region.width*3),max(20,region.height*3)),Image.Resampling.LANCZOS)
     predictions=list(rec.predict(input=np.asarray(region)))
     if len(predictions)!=1:continue
     rec_obj=predictions[0].json.get('res',predictions[0].json)
     data.append(dict(text=str(rec_obj.get('rec_text','')).strip(),score=float(rec_obj.get('rec_score') or 0),
       detector_score=float(score),source_box=[x0+lx,y0+ty,x0+rx,y0+by]))
  except Exception as exc:status='BLOCKED';error=type(exc).__name__+':'+str(exc)[:170]
  con.execute('''INSERT INTO crop_results VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(candidate_id) DO UPDATE SET
     status=excluded.status,crop_box=excluded.crop_box,region_predictions=excluded.region_predictions,
     source_raster_sha=excluded.source_raster_sha,error=excluded.error,checked_utc=excluded.checked_utc''',
    (cid,o['source_id'],int(o['page']),status,json.dumps(rect),json.dumps(data,ensure_ascii=False),source_hash,error,
     __import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat()))
  con.commit();counts[status]+=1
  if (index+1)%40==0:print('V18_GPU_LOCAL_PROGRESS',index+1,dict(counts),flush=True)
 export(con)
def export(con):
 records=[dict(zip(['candidate_id','source_id','page','status','crop_box','region_predictions','source_raster_sha','error','checked_utc'],r))
   for r in con.execute('SELECT * FROM crop_results')]
 with (OUT/'V18-GPU-LOCAL-REGION-READBACK.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(records[0]) if records else ['candidate_id']);w.writeheader();w.writerows(records)
 result={'rows_requested':317,'attempted':len(records),'statuses':dict(Counter(x['status'] for x in records)),
   'candidates_with_readback_regions':sum(bool(json.loads(x['region_predictions'])) for x in records),
   'source_truth_verified':0,'registry_modified':False,'not_full_page_ocr':True}
 (OUT/'V18-GPU-LOCAL-REGION-STATUS.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
