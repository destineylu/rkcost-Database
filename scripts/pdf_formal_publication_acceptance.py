"""Machine/controlled-evidence/business-approval closure audit (read-only DBs)."""
import os,sys,json,sqlite3
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from backend.core.models import (ContractVersion,DocumentLinkRevision,PricePublication,PriceRevision,
   Evidence,SourceOccurrence)
from backend.workbench.pdf_row_reviews import REVIEWS
from backend.workbench.pdf_price_business_signoffs import DB as BUSINESS_DB
from backend.workbench.pdf_review_evidence_bridge import VERSION as REVIEWED_VERSION
from backend.workbench.pdf_formal_publication import SCHEMA as PDF_PUBLICATION_SCHEMA

M=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def count_sqlite(path,query):
 if not path.is_file():return 0
 db=sqlite3.connect('file:'+path.resolve().as_posix()+'?mode=ro',uri=True)
 try:return db.execute(query).fetchone()[0]
 finally:db.close()
def main():
 if settings.WORKBENCH_MODE!='registry':raise RuntimeError('registry only')
 users=get_user_model().objects.filter(is_active=True).exclude(username__startswith='system-')
 c={
  'controlled_pdf_sources':SourceOccurrence.objects.filter(registry_namespace='pdf-price-corpus-source-v1').count(),
  'machine_price_proposals_registered':Evidence.objects.filter(extraction_version='PDF-MACHINE-ROW-PROPOSAL-v1').count(),
  'preflight_pass_rows':count_sqlite(M,"SELECT count(*) FROM pdf_price_publication_preflight WHERE preflight_status='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT'"),
  'controlled_PDFs_with_exact_confirmed_contract_link':DocumentLinkRevision.objects.filter(occurrence__registry_namespace='pdf-price-corpus-source-v1',state='confirmed',next_revision__isnull=True).count(),
  'fully_confirmed_contract_authorities':ContractVersion.objects.filter(authority_state='confirmed',applicability_confirmed=True).count(),
  'named_first_reviewer_accounts':users.filter(user_permissions__codename='review_v9_stage').distinct().count(),
  'named_independent_second_reviewer_accounts':users.filter(user_permissions__codename='add_reviewdecision').distinct().count(),
  'named_publisher_accounts':users.filter(user_permissions__codename='publish_price').distinct().count(),
  'actual_source_first_signatures':count_sqlite(REVIEWS,"SELECT count(*) FROM signatures WHERE stage='first'"),
  'actual_source_second_signatures':count_sqlite(REVIEWS,"SELECT count(*) FROM signatures WHERE stage='second'"),
  'actual_business_first_signatures':count_sqlite(BUSINESS_DB,"SELECT count(*) FROM business_signoffs WHERE stage='first'"),
  'actual_business_second_signatures':count_sqlite(BUSINESS_DB,"SELECT count(*) FROM business_signoffs WHERE stage='second'"),
  'approved_pdf_transcription_evidence':Evidence.objects.filter(extraction_version=REVIEWED_VERSION).count(),
  'real_PDF_formal_price_revisions':PriceRevision.objects.filter(source_snapshot__schema=PDF_PUBLICATION_SCHEMA).count(),
  'published_PDF_historical_prices':PricePublication.objects.filter(price__source_snapshot__schema=PDF_PUBLICATION_SCHEMA).count(),
  'all_formal_price_publications':PricePublication.objects.count(),
 }
 registry=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
 machine=sqlite3.connect('file:'+M.resolve().as_posix()+'?mode=ro',uri=True)
 assert registry.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert machine.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 registry.close();machine.close()
 assert c['controlled_pdf_sources']==504
 assert c['machine_price_proposals_registered']==11601
 assert c['preflight_pass_rows']==5762
 status=dict(as_of_utc=datetime.now(timezone.utc).isoformat(),database_checks='PASS',counts=c,
   still_requires_real_actor=['PDF-to-contract exact confirmed source assignment','confirmed contract business authority',
     'independent human signers and per-source grants','real row+business context double signoffs','independent authorized price publisher'],
   machine_rows_not_confused_with_historical_prices=True)
 out=M.parent/'PDF-FORMAL-PRICE-RELEASE-ACCEPTANCE.json'
 out.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(status,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
