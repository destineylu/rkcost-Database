"""Import proven machine-price PDF sources into the real registry's controlled asset store.

Uses existing authorized SourceAsset importer, audit receipts and idempotency. This
registers source FILES only: no contract authority or price publication is implied.
Existing machine candidates, original PDF files and V9 review queue are read-only.
"""
import argparse
import json
import os
import sys
import sqlite3
import uuid
from pathlib import Path
from datetime import datetime, timezone

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from backend.ingestion.registry import import_batch
from backend.ingestion.storage import LocalStorage
from backend.core.models import SourceAsset, SourceOccurrence, ImportItem

MACHINE=PROJECT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
LEDGER=PROJECT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v16-all-1349-source-ledger.sqlite3'
OUT=PROJECT/'runtime/registry/machine-price-catalog/PDF-SOURCE-REGISTRY-IMPORT.json'
NAMESPACE='pdf-price-corpus-source-v1'

def source_list():
    m=sqlite3.connect('file:'+MACHINE.resolve().as_posix()+'?mode=ro',uri=True)
    l=sqlite3.connect('file:'+LEDGER.resolve().as_posix()+'?mode=ro',uri=True)
    shas={r[0] for r in m.execute('SELECT source_sha256 FROM observations UNION SELECT source_sha256 FROM supplemental_candidates')}
    entries=[{'id':'PDF-SHA:'+sha,'path':path,'sha256':sha,'bytes':bytes_,'extension':'.pdf'}
        for sha,path,bytes_ in l.execute('''SELECT s.sha,s.source_file,p.verified_file_bytes FROM sources s
        JOIN source_provenance_checks p ON p.source_sha=s.sha
        WHERE p.source_pdf_sha256_valid=1''') if sha in shas]
    l.close();m.close()
    if len(entries)!=504 or {x['sha256'] for x in entries}!=shas:
        raise RuntimeError('Machine-source SHA baseline differs from frozen 504 PDFs')
    return sorted(entries,key=lambda x:x['sha256'])

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int,default=504)
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    if not 1<=args.limit<=504:raise ValueError('limit must be 1..504')
    if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Must use registry-only workbench settings')
    importer=get_user_model().objects.get(username='system-t06-registry-importer')
    if not importer.is_active or not importer.has_perm('core.add_sourceasset'):
        raise RuntimeError('Existing authorized source importer permission unavailable')
    records=source_list()
    if args.dry_run:
        print(json.dumps({'eligible_pdfs':len(records),'total_bytes':sum(r['bytes'] for r in records),
             'selected':args.limit,'controlled_root':str(settings.WORKBENCH_ROOT/'evidence'),
             'formal_price_publication':0},ensure_ascii=False,indent=2))
        return
    storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence')
    batches=[]
    selected=records[:args.limit]
    for offset in range(0,len(selected),12):
        group=selected[offset:offset+12]
        # The SHA list pins each chunk's idempotency key even after a process restart.
        receipt_key=uuid.uuid5(uuid.NAMESPACE_URL,NAMESPACE+':'+','.join(x['sha256'] for x in group))
        obj=import_batch(records=group,namespace=NAMESPACE,idempotency_key=receipt_key,
              actor=importer,source_root=PROJECT,storage=storage)
        failed=list(ImportItem.objects.filter(batch=obj,state='failed').values_list('registry_id','error_code'))
        result={'offset':offset,'count':len(group),'batch_id':str(obj.id),'status':obj.state,
                'failures':failed}
        batches.append(result)
        print('batch',offset//12+1,'/',(len(selected)+11)//12,'state',obj.state,'failed',len(failed),flush=True)
    all_eligible_shas={r['sha256'] for r in selected}
    all_occ=list(SourceOccurrence.objects.filter(registry_namespace=NAMESPACE,
                 registry_id__in=[r['id'] for r in selected]).select_related('asset'))
    good={o.asset.sha256 for o in all_occ if o.asset.storage_key and o.asset.verified_sha256==o.asset.sha256
          and o.registry_id=='PDF-SHA:'+o.asset.sha256}
    # Every materialized PDF still has a verified source asset. This cannot approve business price.
    report={'as_of_utc':datetime.now(timezone.utc).isoformat(),'selected_source_pdfs':len(selected),
        'registered_verified_source_assets':len(good),
        'remaining_unregistered_source_pdfs':len(all_eligible_shas-good),
        'controlled_source_bytes':sum(r['bytes'] for r in selected if r['sha256'] in good),
        'batch_states':{s:sum(b['status']==s for b in batches) for s in ('complete','partial','failed')},
        'failures':[f for b in batches for f in b['failures']],
        'source_namespace':NAMESPACE,'formal_historical_prices_approved_by_this_script':0,
        'machine_price_rows_changed':0,'full_pdf_business_truth_verified':False}
    OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if len(good)!=len(all_eligible_shas):raise RuntimeError('Some controlled PDF imports failed')
if __name__=='__main__':main()
