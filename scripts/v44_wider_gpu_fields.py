"""V44 wider crop OCR retry for 249 V41 field disagreement cases only.

Reuse source-raster SHA-verified V41 jobs and GPU model. Neither source nor
machine proposals are altered. OCR evidence is not human field approval.
"""
from pathlib import Path
import sqlite3,json,hashlib,time
from datetime import datetime,timezone
from PIL import Image
import numpy as np,paddle
from paddlex import create_predictor
from v41_targeted_gpu_name_unit import jobs,clean,sha,OUT as OLD,MODEL
ROOT=Path(__file__).resolve().parents[1]
NEW=ROOT/'runtime/registry/machine-price-catalog/v44_widecrop_gpu.sqlite3'
REPORT=NEW.parent/'V44-WIDECROP-NAME-UNIT-RETRY.json'
def predict(model,im,box,right=0,expansion=8):
 a,b,c,d=map(float,box)
 x0=max(0,int(a)-expansion);y0=max(0,int(b)-expansion)
 x1=min(im.width,int(c)+expansion+right);y1=min(im.height,int(d)+expansion)
 region=im.crop((x0,y0,x1,y1)).convert('RGB')
 region=region.resize((max(20,region.width*3),max(20,region.height*3)),Image.Resampling.LANCZOS)
 output=list(model.predict(input=np.asarray(region)))[0].json
 r=output.get('res',output)
 return str(r.get('rec_text','')).strip(),float(r.get('rec_score') or 0.)
def main():
 old=sqlite3.connect('file:'+OLD.resolve().as_posix()+'?mode=ro',uri=True)
 base={r[0]:r for r in old.execute('SELECT candidate_id,expected_name,expected_unit,fresh_name,fresh_unit,name_score,unit_score,verdict FROM readback')}
 old.close()
 pending=[e for e in jobs() if base.get(e[0],()) and base[e[0]][-1]!='NAME_AND_UNIT_STRICT_OCR_CONSENSUS']
 assert len(pending)==249
 db=sqlite3.connect(NEW);db.execute('PRAGMA journal_mode=WAL')
 db.execute("""CREATE TABLE IF NOT EXISTS retry(
  candidate_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,
  name_variant TEXT NOT NULL,unit_variant TEXT NOT NULL,
  name_score REAL NOT NULL,unit_score REAL NOT NULL,
  result TEXT NOT NULL,status TEXT NOT NULL,issue TEXT NOT NULL,
  human_verified INTEGER NOT NULL CHECK(human_verified=0),
  formal_price_approved INTEGER NOT NULL CHECK(formal_price_approved=0));""")
 db.commit()
 pending=[e for e in pending if not db.execute('SELECT 1 FROM retry WHERE candidate_id=?',(e[0],)).fetchone()]
 if pending:
  if not paddle.is_compiled_with_cuda() or not paddle.device.cuda.device_count():raise RuntimeError('GPU absent')
  paddle.set_device('gpu:0')
  model=create_predictor(model_name='PP-OCRv5_server_rec',model_dir=str(MODEL),device='gpu:0')
  prev=None;im=None;validated=set()
  try:
   for i,e in enumerate(pending):
    key,source,page,path,expected_sha,expected_name,expected_unit,nb,ub=e
    name='';unit='';ns=0.;us=0.;status='DONE';error='';verdict='REQUIRES_FURTHER_SOURCE_REVIEW'
    try:
     if path!=prev:
      if im:im.close()
      if path not in validated:
       if sha(path)!=expected_sha:raise ValueError('source image changed')
       validated.add(path)
      prev=path;im=Image.open(path).convert('RGB')
     name,ns=predict(model,im,nb,right=28,expansion=8)
     unit,us=predict(model,im,ub,right=3,expansion=7)
     oldrow=base[key]
     old_name_valid=(len(clean(expected_name))>=2 and clean(expected_name) in clean(oldrow[3]) and oldrow[5]>=0.9)
     old_unit_valid=clean(expected_unit)==clean(oldrow[4]) and oldrow[6]>=0.9
     new_name_valid=(len(clean(expected_name))>=2 and clean(expected_name) in clean(name) and ns>=0.9)
     new_unit_valid=clean(expected_unit)==clean(unit) and us>=0.9
     if (old_name_valid or new_name_valid) and (old_unit_valid or new_unit_valid):
      verdict='WIDER_CROP_CORROBORATES_PREVIOUS_NAME_UNIT'
     elif not new_name_valid:verdict='NAME_STILL_DISAGREES_AFTER_WIDER_CROP'
     else:verdict='UNIT_STILL_DISAGREES_AFTER_WIDER_CROP'
    except Exception as exc:
     status='BLOCKED';error=type(exc).__name__+':'+str(exc)[:180]
    vals=(key,source,page,name,unit,ns,us,verdict,status,error,0,0)
    db.execute('INSERT INTO retry VALUES('+','.join('?' for _ in vals)+')',vals);db.commit()
    if (i+1)%70==0:print('GPU_RETRY',i+1,'/',len(pending),flush=True)
  finally:
   if im:im.close()
 totals=dict(db.execute('SELECT result,count(*) FROM retry GROUP BY result'))
 n=db.execute('SELECT count(*) FROM retry').fetchone()[0]
 assert n==249
 report={'completed_utc':datetime.now(timezone.utc).isoformat(),'original_uncertain_fields':249,
   'wider_crop_retries':n,'second_variant_counts':totals,
   'still_requires_original_source_semantic_and_contract_proof':True,
   'publication_approved':0}
 REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2));db.close()
if __name__=='__main__':main()
