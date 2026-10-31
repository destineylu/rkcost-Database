"""Freeze all current structured Registry machine-price candidates in contract-group
release packages; idempotent and reversible only through future audited versions.

Not human review or publication. Reconciles all source evidence fingerprints.
"""
import os,sys,json,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from backend.core.models import MachinePriceIntake,MachinePriceReleaseBatch
from backend.core.validation import canonical_digest
from django.db import transaction

def members(group_rows):
    return [{'intake_id':str(x.id),'kind':x.source_kind,'record_id':x.source_record_id,
             'source_sha256':x.source_sha256,
             'evidence_snapshot_sha256':x.evidence_snapshot_sha256,
             'preflight':x.preliminary_preflight}
            for x in sorted(group_rows,key=lambda z:(z.source_sha256,z.source_kind,z.source_record_id))]
def run():
    if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry only')
    groups=collections.defaultdict(list)
    for x in MachinePriceIntake.objects.all().iterator(chunk_size=250):
        groups[x.group_key].append(x)
    assert len(groups)==339 and sum(map(len,groups.values()))==11601
    previous={x.group_key:x for x in MachinePriceReleaseBatch.objects.all()}
    new=[]
    for key,data in sorted(groups.items()):
        content=members(data)
        payload={'group_key':key,'membership':content,'membership_sha256':canonical_digest(content),
                 'source_count':len({x.source_sha256 for x in data}),'item_count':len(data),
                 'preliminary_machine_pass':sum(x.preliminary_preflight=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' for x in data),
                 'publication_state':'PENDING_HUMAN_AUTHORITY'}
        old=previous.get(key)
        if old:
            for field,value in payload.items():
                if getattr(old,field)!=value:
                    raise RuntimeError('Frozen release batch changed without new release: '+key)
        else:new.append(MachinePriceReleaseBatch(**payload))
    with transaction.atomic():
        MachinePriceReleaseBatch.objects.bulk_create(new,batch_size=60)
    total=MachinePriceReleaseBatch.objects.count()
    assert total==len(groups)
    assert sum(MachinePriceReleaseBatch.objects.values_list('item_count',flat=True))==11601
    assert sum(MachinePriceReleaseBatch.objects.values_list('preliminary_machine_pass',flat=True))==5762
    assert MachinePriceReleaseBatch.objects.exclude(publication_state='PENDING_HUMAN_AUTHORITY').count()==0
    result={'verified_utc':datetime.now(timezone.utc).isoformat(),
            'formal_Registry_release_batches':total,
            'created_this_run':len(new),
            'frozen_structured_PDF_candidates':11601,
            'preliminary_machine_pass_only':5762,
            'approval_decisions_created':0,'official_historical_price_publications_created':0,
            'release_state':'PENDING_HUMAN_AUTHORITY',
            'contract_grouping_is_not_confirmation':True}
    out=ROOT/'runtime/registry/machine-price-catalog/PDF-CONTRACT-GROUP-RELEASE-BATCHES.json'
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':run()
