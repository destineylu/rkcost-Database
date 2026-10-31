"""V41 GPU-crop second-read of V17 item-name/unit proposals on 354 focused pages.
No original source or Registry publication mutation.
"""
import csv,json,sqlite3,hashlib,time,argparse
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from PIL import Image
import numpy as np,paddle
from paddlex import create_predictor
R=Path(__file__).resolve().parents[1]
B=R/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
M=R/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
OUT=M.parent/'v41_name_unit_gpu.sqlite3'
MODEL=Path.home()/'.paddlex/official_models/PP-OCRv5_server_rec'
def clean(s):return ''.join(c for c in str(s).casefold() if c.isalnum())
def sha(p):
 h=hashlib.sha256()
 with Path(p).open('rb') as f:
  for x in iter(lambda:f.read(1048576),b''):h.update(x)
 return h.hexdigest()
def jobs():
 c=sqlite3.connect(M)
 target={(a,int(b)) for a,b in c.execute("SELECT source_sha256,page FROM v39_visual_adjusted_critical_actions WHERE final_action='MACHINE_NUMERIC_RECOVERY_FINISHED_RECALL_STILL_OPEN'")}
 good={(a,int(b)) for a,b in c.execute("SELECT source_sha256,page FROM v35_independent_original_visual_comparison WHERE analysis_outcome='VISUAL_RERENDER_SIMILARITY_SUPPORTED'")}
 real={x[0] for x in c.execute("SELECT candidate_id FROM v34_missing_row_candidate_reconciliation WHERE classification='POSSIBLE_MISSING_ROW_DIGITS_RECORROBORATED'")}
 c.close()
 db=sqlite3.connect('file:'+(B/'v17-original-row-evidence/v17-row-evidence.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
 ras={(a,int(b)):(p,h) for a,b,p,h in db.execute('SELECT source_sha,page,raster_path,expected_sha FROM page_evidence')};db.close()
 entries=[]
 with (B/'v16-row-candidate-triage/V17-940-SOURCE-UNMATCHED-STRONG-MACHINE-PROPOSALS.csv').open(encoding='utf-8-sig',newline='') as f:
  for e in csv.DictReader(f):
   k=(e['source_sha256'],int(e['page']))
   if k not in target or k not in good or e['candidate_id'] not in real or k not in ras:continue
   if not e['item_name_proposal'].strip() or not e['unit_proposal'].strip():continue
   coords={}
   for fld in ('name','unit'):
    pieces=json.loads(e[fld+'_bbox_score_json'])
    if not pieces:break
    coords[fld]=[min(float(t['bbox'][0]) for t in pieces),
                 min(float(t['bbox'][1]) for t in pieces),
                 max(float(t['bbox'][2]) for t in pieces),
                 max(float(t['bbox'][3]) for t in pieces)]
   if len(coords)!=2:continue
   entries.append((e['candidate_id'],e['source_sha256'],int(e['page']),
                   ras[k][0],ras[k][1],e['item_name_proposal'],e['unit_proposal'],
                   coords['name'],coords['unit']))
 return entries
def recognize(model,im,box):
 a,b,c,d=[float(x) for x in box]
 rect=(max(0,int(a)-4),max(0,int(b)-4),min(im.width,int(c)+5),min(im.height,int(d)+5))
 area=im.crop(rect)
 area=area.resize((max(20,area.width*3),max(20,area.height*3)),Image.Resampling.LANCZOS)
 data=list(model.predict(input=np.asarray(area)))[0].json
 res=data.get('res',data)
 return str(res.get('rec_text','')).strip(),float(res.get('rec_score') or 0)
def main():
 p=argparse.ArgumentParser();p.add_argument('--limit',type=int,default=0);p.add_argument('--max-minutes',type=float,default=7);a=p.parse_args()
 entries=jobs();print('TOTAL_TARGET_CROPS',len(entries)*2,'records',len(entries),flush=True)
 db=sqlite3.connect(OUT,timeout=30)
 db.execute('CREATE TABLE IF NOT EXISTS readback(candidate_id TEXT PRIMARY KEY,source_sha256 TEXT,page INTEGER,raster_sha TEXT,expected_name TEXT,expected_unit TEXT,fresh_name TEXT,fresh_unit TEXT,name_score REAL,unit_score REAL,verdict TEXT,status TEXT,error TEXT,observed_utc TEXT,human_verified INTEGER NOT NULL CHECK(human_verified=0),price_approved INTEGER NOT NULL CHECK(price_approved=0))')
 db.commit()
 pending=[e for e in entries if not db.execute('SELECT 1 FROM readback WHERE candidate_id=?',(e[0],)).fetchone()]
 print('STILL_PENDING',len(pending),flush=True)
 if pending:
  if not paddle.is_compiled_with_cuda() or not paddle.device.cuda.device_count():raise RuntimeError('GPU not enabled')
  paddle.set_device('gpu:0')
  predictor=create_predictor(model_name='PP-OCRv5_server_rec',model_dir=str(MODEL),device='gpu:0')
  start=time.monotonic();last=None;im=None
  try:
   for i,e in enumerate(pending):
    if a.limit and i>=a.limit:break
    if time.monotonic()-start>a.max_minutes*60:break
    ident,source,page,path,hash_,name,unit,nbox,ubox=e
    outcome='BLOCKED';msg='';freshname='';freshunit='';ns=0.;us=0.;verdict='OCR_READBACK_FAILED'
    try:
     if path!=last:
      if im:im.close()
      if sha(path)!=hash_:raise RuntimeError('Source page raster SHA mismatch')
      last=path;im=Image.open(path).convert('RGB')
     freshname,ns=recognize(predictor,im,nbox)
     freshunit,us=recognize(predictor,im,ubox)
     name_ok=len(clean(name))>=2 and clean(name) in clean(freshname) and ns>=0.9
     unit_ok=clean(unit)==clean(freshunit) and us>=0.9
     verdict='NAME_AND_UNIT_STRICT_OCR_CONSENSUS' if name_ok and unit_ok else ('NAME_OCR_ONLY' if name_ok else 'UNIT_OCR_ONLY' if unit_ok else 'NAME_UNIT_CROP_CONFLICT')
     outcome='DONE'
    except Exception as exc:msg=type(exc).__name__+':'+str(exc)[:180]
    record=(ident,source,page,hash_,name,unit,freshname,freshunit,ns,us,verdict,outcome,msg,datetime.now(timezone.utc).isoformat(),0,0)
    db.execute('INSERT INTO readback VALUES('+','.join('?' for _ in record)+')',record);db.commit()
    if (i+1)%100==0:print('GPU_PROGRESS',i+1,'of',len(pending),flush=True)
  finally:
   if im:im.close()
 result=dict(db.execute('SELECT verdict,count(*) FROM readback GROUP BY verdict'))
 status=dict(db.execute('SELECT status,count(*) FROM readback GROUP BY status'))
 report={'eligible':len(entries),'already_checked':sum(status.values()),'results':result,'statuses':status,'human_price_truth_verified':0}
 (M.parent/'V41-TARGETED-GPU-NAME-UNIT-AUDIT.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));db.close()
if __name__=='__main__':main()
