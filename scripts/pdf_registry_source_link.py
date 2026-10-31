"""Bind every machine price source SHA to an actual controlled Registry PDF/evidence.

Not a price-field certification. Only whole-file evidence IDs are used here.
"""
import os,sys,sqlite3,json
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from backend.core.models import SourceOccurrence,Evidence
M=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
NAMESPACE='pdf-price-corpus-source-v1'
def main():
 if settings.WORKBENCH_MODE!='registry':raise RuntimeError('registry required')
 machine=sqlite3.connect(M);machine.execute('PRAGMA busy_timeout=30000')
 machine.execute('''CREATE TABLE IF NOT EXISTS verified_source_registry_links(
 source_sha256 TEXT PRIMARY KEY,source_asset_id TEXT NOT NULL,
 source_occurrence_id TEXT NOT NULL,whole_pdf_evidence_id TEXT NOT NULL,
 original_path TEXT NOT NULL,verified_storage_key TEXT NOT NULL,
 source_document_registered INTEGER NOT NULL CHECK(source_document_registered=1),
 row_price_truth_approved INTEGER NOT NULL CHECK(row_price_truth_approved=0))''')
 want={r[0] for r in machine.execute('SELECT source_sha256 FROM observations UNION SELECT source_sha256 FROM supplemental_candidates')}
 assert len(want)==504
 occs=list(SourceOccurrence.objects.filter(registry_namespace=NAMESPACE).select_related('asset'))
 lookup={o.asset.sha256:o for o in occs if o.asset.sha256 in want and o.registry_id=='PDF-SHA:'+o.asset.sha256}
 assert set(lookup)==want,(len(lookup),len(want))
 srcids=[o.id for o in lookup.values()]
 evidences={str(e.occurrence_id):e for e in Evidence.objects.filter(occurrence_id__in=srcids,key='whole-original',extraction_version='T06-registration-v1')}
 assert len(evidences)==504
 added=0;machine.execute('BEGIN IMMEDIATE')
 for sha,o in lookup.items():
  assert o.asset.storage_key and o.asset.verified_sha256==sha and o.asset.extension=='.pdf'
  e=evidences[str(o.id)];assert e.locator=={'kind':'file'} and e.extraction_method=='registration_only'
  val=(sha,str(o.asset_id),str(o.pk),str(e.pk),o.original_path,o.asset.storage_key,1,0)
  old=machine.execute('SELECT * FROM verified_source_registry_links WHERE source_sha256=?',(sha,)).fetchone()
  if old:
   if old!=val:raise RuntimeError('Registry source link changed unexpectedly')
  else:machine.execute('INSERT INTO verified_source_registry_links VALUES(?,?,?,?,?,?,?,?)',val);added+=1
 machine.commit()
 assert machine.execute('SELECT count(*) FROM verified_source_registry_links').fetchone()[0]==504
 assert machine.execute('SELECT count(*) FROM observations WHERE source_sha256 NOT IN (SELECT source_sha256 FROM verified_source_registry_links)').fetchone()[0]==0
 assert machine.execute('SELECT count(*) FROM supplemental_candidates WHERE source_sha256 NOT IN (SELECT source_sha256 FROM verified_source_registry_links)').fetchone()[0]==0
 assert machine.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 result={'as_of_utc':datetime.now(timezone.utc).isoformat(),'controlled_pdf_sources_linked':504,'new_links':added,
  'machine_candidate_rows_with_registry_source':11601,'human_approved_unit_prices':0,
  'evidence_kind':'WHOLE_PDF_SOURCE_REGISTRATION_NOT_ROW_OR_PRICE_APPROVAL'}
 (M.parent/'PDF-REGISTRY-SOURCE-LINKS.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False,indent=2));machine.close()
if __name__=='__main__':main()
