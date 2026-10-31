"""ONE-TIME / resumable direct structured PDF pricing intake to official Registry.

NO OCR, NO machine correction, NO approval, NO formal PricePublication.
Only frozen machine observations already linked to immutable Registry Evidence.
Safe to restart and re-run; verifies row-by-row source attribution.
"""
import os,sys,sqlite3,json
from pathlib import Path
from datetime import datetime,timezone
from django.db import transaction
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from backend.core.models import MachinePriceIntake,Evidence,SourceOccurrence
from backend.core.validation import canonical_digest

M=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
REPORT=M.parent/'STRUCTURED-PDF-PRICE-REGISTRY-INGESTION.json'
FIELDS=('item_name','unit','quantity','unit_price','amount')

def run():
 if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry-only intake')
 machine=sqlite3.connect('file:'+M.resolve().as_posix()+'?mode=ro',uri=True)
 machine.row_factory=sqlite3.Row
 sql="""SELECT 'draft' kind,draft_id record_id,source_sha256,source_id,page,
 item_name,unit,quantity,unit_price,amount FROM observations
 UNION ALL SELECT 'supplement',candidate_id,source_sha256,source_id,page,
 item_name,unit,quantity,unit_price,amount FROM supplemental_candidates
 ORDER BY source_sha256,kind,record_id"""
 candidates=[dict(x) for x in machine.execute(sql)]
 assert len(candidates)==11601
 preflight={(r['kind'],r['record_id']):dict(r) for r in machine.execute('SELECT * FROM pdf_price_publication_preflight')}
 links={(r['kind'],r['record_id']):dict(r) for r in machine.execute('SELECT * FROM machine_registry_row_evidence_links')}
 groups={r['source_sha256']:r['group_key'] for r in machine.execute('SELECT source_sha256,group_key FROM pdf_contract_group_candidates')}
 assert len(links)==len(preflight)==len(candidates)==11601 and len(groups)==504
 evidence_by_id={str(e.id):e for e in Evidence.objects.filter(extraction_version='PDF-MACHINE-ROW-PROPOSAL-v1')}
 assert len(evidence_by_id)==11601
 occurrence={str(o.id):o for o in SourceOccurrence.objects.filter(registry_namespace='pdf-price-corpus-source-v1').select_related('asset')}
 assert len(occurrence)==504
 previous={(x.source_kind,x.source_record_id):x for x in MachinePriceIntake.objects.all()}
 created=0;verified=0;batch=[]
 def write_batch():
  nonlocal created
  if not batch:return
  with transaction.atomic():MachinePriceIntake.objects.bulk_create(batch,batch_size=250)
  created+=len(batch);batch.clear()
 for r in candidates:
  pair=(r['kind'],r['record_id'])
  l=links[pair]
  e=evidence_by_id[l['evidence_uuid']]
  o=occurrence[l['source_occurrence_uuid']]
  snapshot=e.raw_observation
  if e.occurrence_id!=o.id or o.asset.sha256!=r['source_sha256'] or str(e.id)!=l['evidence_uuid']:
   raise RuntimeError('Source/evidence mismatch for '+r['record_id'])
  if not snapshot.get('machine_extraction_only') or snapshot.get('human_approval') is not False:
   raise RuntimeError('Unexpected machine proof authority status')
  if (snapshot['machine_kind'],snapshot['machine_record_id'],snapshot['source_sha256'],snapshot['source_id']) != (r['kind'],r['record_id'],r['source_sha256'],r['source_id']):
   raise RuntimeError('Machine evidence identity changed')
  if any(snapshot['machine_fields'][field]!=r[field] for field in FIELDS):
   raise RuntimeError('Frozen machine value conflict')
  if e.locator.get('page')!=int(r['page']):raise RuntimeError('PDF row page changed')
  f=preflight[pair]
  if f['source_sha256']!=r['source_sha256'] or int(f['page'])!=int(r['page']):
   raise RuntimeError('Preflight page differs')
  group=groups[r['source_sha256']]
  flags=json.loads(f['blocking_reasons_json'])
  if not isinstance(flags,list):raise RuntimeError('Preflight flags are not a list')
  attrs={'occurrence_id':o.id,'evidence_id':e.id,'source_kind':r['kind'],
      'source_record_id':r['record_id'],'source_id':r['source_id'],
      'source_sha256':r['source_sha256'],'page':int(r['page']),
      'item_name':r['item_name'],'unit_raw':r['unit'],'quantity_raw':r['quantity'],
      'unit_price_raw':r['unit_price'],'amount_raw':r['amount'],
      'preliminary_preflight':f['preflight_status'],'group_key':group,
      'evidence_snapshot_sha256':canonical_digest(snapshot),
      'machine_flags':flags,'publication_status':'UNAPPROVED_MACHINE_INTAKE'}
  if pair in previous:
   old=previous[pair]
   for field,value in attrs.items():
    if getattr(old,field)!=value:raise RuntimeError('Registry intake differs from frozen machine source: '+r['record_id']+' / '+field)
   verified+=1
  else:
   batch.append(MachinePriceIntake(**attrs))
   if len(batch)>=250:write_batch()
 write_batch()
 total=MachinePriceIntake.objects.count()
 assert total==len(candidates) and total==created+verified
 assert MachinePriceIntake.objects.exclude(publication_status='UNAPPROVED_MACHINE_INTAKE').count()==0
 assert MachinePriceIntake.objects.values('source_sha256').distinct().count()==504
 assert MachinePriceIntake.objects.filter(preliminary_preflight='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT').count()==5762
 report={'timestamp_utc':datetime.now(timezone.utc).isoformat(),
  'structured_rows_in_official_Registry':total,
  'new_structured_rows_this_run':created,
  'verified_existing_rows':verified,'controlled_original_PDFs':504,
  'preflight_priority_rows':5762,'machine_hold_rows':5839,
  'machine_Evidence_all_resolved':len(evidence_by_id),
  'source_price_text_as_extracted_no_new_OCR':True,
  'status':'UNAPPROVED_MACHINE_INTAKE',
  'formal_historical_Prices_approved':0,
  'quotations_may_reference_unapproved_intake':False}
 REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
 machine.close()
if __name__=='__main__':run()
