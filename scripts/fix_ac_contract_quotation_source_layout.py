"""Targeted source-order and building correction for one already-ingested contract.

No OCR, no primary row edits, no deletion, no source contract authority or
historical price approval. A/C section boundaries grounded in inspected original
F1759/F3057 printed AC座 cleaning quotation and retained machine line numbers.
"""
from pathlib import Path
import os,sys,re,json,collections
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db import transaction
from backend.core.models import MachinePriceIntake,MachinePriceSourcePlacement,PricePublication,MachinePriceReleaseBatch
from django.conf import settings
EXACT_GROUP='CODE:RK-F-GC-2025-077'
FILES={'F1759':27,'F3057':1}
ROW_RE=re.compile(r'-p(?P<page>\d+)-OCR-t(?P<table>\d+)-r(?P<row>\d+)-g(?P<group>\d+)$')

def main():
 assert settings.WORKBENCH_MODE=='registry'
 originals=list(MachinePriceIntake.objects.filter(group_key=EXACT_GROUP).order_by('source_id','source_record_id'))
 assert len(originals)==66 and collections.Counter(x.source_id for x in originals)=={'F1759':32,'F3057':34}
 placements=[]
 for item in originals:
  assert item.source_id in FILES and item.page==FILES[item.source_id] and item.source_kind=='draft'
  m=ROW_RE.search(item.source_record_id)
  if not m or int(m.group('page'))!=item.page or int(m.group('table'))!=0 or int(m.group('group'))!=0:
   raise ValueError('This intake row cannot be safely placed using the original machine physical row ID')
  line=int(m.group('row'))
  if line not in range(1,37):raise ValueError('Unexpected source page row index')
  building='A座' if line<=16 else 'C座'
  position=line if building=='A座' else line-16
  attrs=dict(intake=item,building_label=building,source_page=item.page,
             printed_machine_row_number=line,building_sequence_number=position,
             source_basis='F1759_F3057_AC_BUILDINGS_SOURCE_PDF_AND_OCR_LINE_ID',
             confirmation_state='SOURCE_LAYOUT_RECONSTRUCTED_PENDING_CONFIRMATION')
  existing=MachinePriceSourcePlacement.objects.filter(intake=item).first()
  if existing:
   for k,v in attrs.items():
    if getattr(existing,k)!=v:raise RuntimeError('Immutable source layout collision: '+item.source_record_id)
  else:placements.append(MachinePriceSourcePlacement(**attrs))
 with transaction.atomic():
  MachinePriceSourcePlacement.objects.bulk_create(placements,batch_size=80)
 checked=list(MachinePriceSourcePlacement.objects.filter(intake__group_key=EXACT_GROUP)
             .select_related('intake').order_by('intake__source_id','building_label','building_sequence_number'))
 assert len(checked)==66 and len({x.intake_id for x in checked})==66
 assert all(x.building_sequence_number==(x.printed_machine_row_number if x.building_label=='A座' else x.printed_machine_row_number-16) for x in checked)
 by_building=collections.Counter((x.intake.source_id,x.building_label) for x in checked)
 assert by_building=={('F1759','A座'):14,('F1759','C座'):18,('F3057','A座'):15,('F3057','C座'):19}
 gaps={}
 for sid in FILES:
  for section in ('A座','C座'):
   present={x.building_sequence_number for x in checked if x.intake.source_id==sid and x.building_label==section}
   gaps[sid+'_'+section]=[i for i in range(min(present),max(present)+1) if i not in present]
 assert MachinePriceIntake.objects.count()==11601
 assert MachinePriceReleaseBatch.objects.count()==339
 assert PricePublication.objects.count()==0
 summary={'checked_utc':datetime.now(timezone.utc).isoformat(),
   'contract_candidate_group':EXACT_GROUP,
   'layout_rows_persisted':len(checked),'created_this_run':len(placements),
   'source_building_counts':{s+'_'+b:n for (s,b),n in by_building.items()},
   'source_machine_row_gaps_possible_not_proven_missing':gaps,
   'source_original_MachinePriceIntake_unchanged':True,
   'formal_price_approvals':0,
   'status':'source_layout_reconstructed_pending_business_confirmation',
   'note':'Machine section placement is a separate provenance index, not a confirmation of missing rows, valid contract or award price.'}
 path=ROOT/'runtime/registry/machine-price-catalog/F1759-F3057-AC-SOURCE-LAYOUT-RECONCILIATION.json'
 path.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
