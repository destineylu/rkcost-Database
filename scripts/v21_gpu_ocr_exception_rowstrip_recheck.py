"""V21 OCR exception row-strip targeted GPU V5 review, checkpointed; never whole PDF OCR."""
from __future__ import annotations
import csv,json,sqlite3,time,collections,argparse
from pathlib import Path
from datetime import datetime,timezone
import numpy as np
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
V16=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
FILES=V16/'v20-ordinary-source-image-packets/V20-837-ORIGINAL-ROW-IMAGE-EVIDENCE.csv'
OUT=V16/'v21-ocr-exception-gpu-rowstrips';OUT.mkdir(parents=True,exist_ok=True)
DB=OUT/'v21-targeted-gpu-row-checkpoints.sqlite3'
def input_rows():
 with FILES.open(encoding='utf-8-sig',newline='') as f:return [r for r in csv.DictReader(f) if r['kind']=='OCR']
def export(con):
 data=[dict(draft_id=x[0],source_id=x[1],page=x[2],status=x[3],regions=x[4],
   error=x[5],checked_utc=x[6]) for x in con.execute('select draft_id,source_id,page,status,regions,error,checked_utc from records')]
 with (OUT/'V21-OCR-323-ROWSTRIP-READBACK.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(data[0]) if data else ['draft_id']);w.writeheader();w.writerows(data)
 summary=dict(timestamp=datetime.now(timezone.utc).isoformat(),target=323,completed=len(data),
  statuses=dict(collections.Counter(x['status'] for x in data)),recognition_regions=sum(len(json.loads(x['regions'])) for x in data),
  original_source_verified=False,source_business_truth_verified=False,registry_unchanged=True)
 (OUT/'V21-OCR-ROWSTRIP-STATUS.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
def main():
 arg=argparse.ArgumentParser();arg.add_argument('--max-minutes',type=float,default=4);arg.add_argument('--max-rows',type=int,default=0);a=arg.parse_args()
 rows=input_rows();assert len(rows)==323
 con=sqlite3.connect(DB);con.execute('PRAGMA journal_mode=WAL');con.execute('PRAGMA busy_timeout=30000')
 con.execute('CREATE TABLE IF NOT EXISTS records(draft_id TEXT PRIMARY KEY,source_id TEXT,page INTEGER,status TEXT,regions TEXT,error TEXT,checked_utc TEXT)');con.commit()
 todo=[x for x in rows if not con.execute("SELECT 1 FROM records WHERE draft_id=? AND status='DONE'",(x['draft_id'],)).fetchone()]
 if not todo:export(con);return
 import paddle
 from paddlex import create_predictor
 if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:raise RuntimeError('GPU offline no CPU fallback')
 paddle.set_device('gpu:0')
 md=Path.home()/'.paddlex/official_models'
 det=create_predictor(model_name='PP-OCRv5_server_det',model_dir=str(md/'PP-OCRv5_server_det'),device='gpu:0')
 rec=create_predictor(model_name='PP-OCRv5_server_rec',model_dir=str(md/'PP-OCRv5_server_rec'),device='gpu:0')
 start=time.monotonic();num=0
 for r in todo:
  if a.max_rows and num>=a.max_rows:break
  if time.monotonic()-start>a.max_minutes*60:break
  status='DONE';error='';regions=[]
  try:
   with Image.open(r['row_image']) as im:pic=im.convert('RGB')
   res=list(det.predict(input=np.asarray(pic)))
   obj=res[0].json.get('res',res[0].json)
   polys=obj.get('dt_polys',[]);ds=obj.get('dt_scores',[])
   assert len(polys)==len(ds)
   for poly,score in zip(polys,ds):
    poly=poly.tolist() if hasattr(poly,'tolist') else poly
    xs=[float(q[0]) for q in poly];ys=[float(q[1]) for q in poly]
    x0=max(0,int(min(xs))-2);y0=max(0,int(min(ys))-2);x1=min(pic.width,int(max(xs))+3);y1=min(pic.height,int(max(ys))+3)
    if x1-x0<3 or y1-y0<3:continue
    cr=pic.crop((x0,y0,x1,y1))
    cr=cr.resize((max(20,cr.width*3),max(20,cr.height*3)),Image.Resampling.LANCZOS)
    rets=list(rec.predict(input=np.asarray(cr)))
    if len(rets)!=1:continue
    rr=rets[0].json.get('res',rets[0].json)
    regions.append(dict(text=str(rr.get('rec_text','')),score=float(rr.get('rec_score') or 0),
       detector_score=float(score),row_image_box=[x0,y0,x1,y1]))
  except Exception as e:status='BLOCKED';error=type(e).__name__+':'+str(e)[:140]
  con.execute('INSERT OR REPLACE INTO records VALUES(?,?,?,?,?,?,?)',
    (r['draft_id'],r['source_id'],r['page'],status,json.dumps(regions,ensure_ascii=False),error,
     datetime.now(timezone.utc).isoformat()));con.commit()
  num+=1
  if num%40==0:print('TARGETED_ROW_GPU_PROGRESS',num,flush=True)
 export(con)
if __name__=='__main__':main()
