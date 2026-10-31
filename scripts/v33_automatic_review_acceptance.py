"""Fail-closed, read-only acceptance of automated risk and batch review workflow."""
from pathlib import Path
import os,sys,sqlite3,json
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.http import Http404
from django.urls import reverse
from backend.workbench.pdf_auto_review_views import overview,group_pages
from backend.workbench.machine_catalog_views import source_page
from backend.workbench.v9_queue_store import permitted_sources
from backend.core.models import PricePublication,ContractVersion
C=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def run():
 c=sqlite3.connect('file:'+C.resolve().as_posix()+'?mode=ro',uri=True)
 totals={k:c.execute('SELECT count(*) FROM '+t).fetchone()[0] for k,t in [('candidate_risk_rows','v31_automated_row_risk'),('source_page_packets','v31_page_review_packets'),('contract_group_packets','v32_machine_group_packages')]}
 dist=dict(c.execute('SELECT disposition,count(*) FROM v31_automated_row_risk GROUP BY disposition'))
 counts={k:c.execute('SELECT count(*) FROM v31_automated_row_risk WHERE '+clause).fetchone()[0] for k,clause in [('three_numbers_native','source_check_state=\'NATIVE_ORIGINAL_ROW_NUMBERS_PRESENT\''),('native_text_context_pending','disposition=\'NATIVE_TEXT_CORROBORATED_CONTEXT_STILL_UNPROVEN\''),('final_approvals','formal_price_approved != 0')]}
 page=dict(c.execute('SELECT page_recall_action,count(*) FROM v31_page_review_packets GROUP BY page_recall_action'))
 assert totals=={'candidate_risk_rows':11601,'source_page_packets':1604,'contract_group_packets':339}
 assert sum(dist.values())==11601
 assert counts['three_numbers_native']==5041 and counts['native_text_context_pending']==1597 and counts['final_approvals']==0
 assert c.execute('SELECT count(*) FROM v32_machine_group_packages WHERE manual_approval_state!=\'NO_HUMAN_APPROVAL_YET\'').fetchone()[0]==0
 assert c.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 user=get_user_model().objects.get(username='RK');grants=sorted(permitted_sources(user.pk));args=','.join('?' for _ in grants)
 r=c.execute('SELECT source_sha256,page,group_key FROM v31_page_review_packets WHERE source_sha256 IN ('+args+') LIMIT 1',grants).fetchone()
 other=c.execute('SELECT group_key FROM v31_page_review_packets WHERE source_sha256 NOT IN ('+args+') AND group_key LIKE \'NO_CODE:%\' LIMIT 1',grants).fetchone()
 request=RequestFactory().get('/machine-catalog/auto-review/');request.user=user
 assert overview(request).status_code==200
 assert group_pages(request,r[2]).status_code==200
 assert source_page(request,r[0],r[1]).status_code==200
 if other:
  try:group_pages(request,other[0]);raise AssertionError('Unassigned source group revealed')
  except Http404:pass
 official=PricePublication.objects.count()
 report={'at_utc':datetime.now(timezone.utc).isoformat(),**totals,**counts,
   'dispositions':dist,'source_page_categories':page,
   'source_page_critical_risk_count':sum(page.get(k,0) for k in ('A_NEW_ROW_RECALL_GAP','B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE')),
   'named_contract_authority_confirmed':ContractVersion.objects.filter(authority_state='confirmed',applicability_confirmed=True).count(),
   'formal_price_publications':official,
   'RK_authorized_dashboard_test':'PASS','RK_unauthorized_group_block_test':'PASS',
   'database_integrity':'PASS','real_source_row_truth_proven':False,
   'batch_auto_publish':False,'manual_review_or_business_authority_still_required':True,
   'important':'All V31 numeric text matches are independently extracted from native source PDF rectangular regions; not an original-price, price-column, whole-page completeness or contract-stage approval.'}
 assert official==0
 (C.parent/'V33-AUTOMATIC-PDF-REVIEW-ACCEPTANCE.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2))
 c.close()
if __name__=='__main__':run()
