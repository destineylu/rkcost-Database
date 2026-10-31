"""Read-only integration acceptance for PDF candidate grouping and quote adapters."""
import os,sys,json,sqlite3
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from django.db import connection
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.quotation.services import summary,search_page,published_pdf_search
from backend.workbench.pdf_contract_groups_views import index as group_index
from backend.workbench.v9_queue_store import permitted_sources
from backend.core.models import PricePublication
M=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'

def main():
    if settings.WORKBENCH_MODE!='registry':raise RuntimeError('Registry only')
    m=sqlite3.connect('file:'+M.resolve().as_posix()+'?mode=ro',uri=True)
    counts=dict(m.execute('SELECT group_basis,count(*) FROM pdf_contract_group_candidates GROUP BY group_basis'))
    total=m.execute('SELECT count(*) FROM pdf_contract_group_candidates').fetchone()[0]
    groups=m.execute('SELECT count(DISTINCT group_key) FROM pdf_contract_group_candidates').fetchone()[0]
    exact=m.execute('SELECT count(*) FROM pdf_contract_group_candidates WHERE contract_version_candidate_id IS NOT NULL').fetchone()[0]
    original=m.execute('SELECT count(*) FROM observations').fetchone()[0]
    supplemental=m.execute('SELECT count(*) FROM supplemental_candidates').fetchone()[0]
    assert (total,groups,original,supplemental)==(504,339,9976,1625)
    assert counts['EXACT_CONTRACT_CODE_FROM_SOURCE_PATH_NOT_VERIFIED']==400
    assert counts['NO_UNAMBIGUOUS_CONTRACT_CODE']==104
    assert m.execute('SELECT count(*) FROM pdf_contract_group_candidates WHERE business_contract_confirmed<>0 OR automatic_price_authority_granted<>0').fetchone()[0]==0
    assert m.execute('PRAGMA quick_check').fetchone()[0]=='ok';m.close()
    assert connection.cursor().execute('PRAGMA quick_check').fetchone()[0]=='ok'
    migration_applied=connection.cursor().execute("SELECT count(*) FROM django_migrations WHERE app='quotation' AND name LIKE '0002_quoteline_pdf_reference%'").fetchone()[0]==1
    assert migration_applied
    drafts=list(QuoteDraft.objects.select_related('owner'))
    lines=QuoteLine.objects.count()
    for q in drafts:
        r=summary(q)
        assert len(r['rows'])==q.lines.count()
    assert QuoteLine.objects.filter(reference__isnull=True,pdf_reference__isnull=True).count()==0
    assert QuoteLine.objects.filter(reference__isnull=False,pdf_reference__isnull=False).count()==0
    rk=get_user_model().objects.get(username='RK')
    request=RequestFactory().get('/machine-catalog/contract-groups/');request.user=rk
    assert group_index(request).status_code==200
    assert len(permitted_sources(rk.pk))>=1
    pdf=published_pdf_search(rk,'装修')
    published=PricePublication.objects.filter(price__input_key__startswith='PDF:').count()
    assert published==0 and not pdf['rows']
    status={'at_utc':datetime.now(timezone.utc).isoformat(),
       'source_pdfs_grouped':total,'source_groups':groups,
       'explicit_contract_code_source_pdfs':400,'no_unambiguous_contract_code_pdfs':104,
       'exact_existing_registry_contract_number_matches':exact,
       'contract_candidate_proposals_automatically_confirmed':0,
       'original_machine_drafts':original,'supplemental_machine_candidates':supplemental,
       'existing_quotation_drafts_retained':len(drafts),'existing_quote_lines_retained':lines,
       'quotes_without_a_historical_reference':0,
       'quote_lines_referencing_both_PDF_and_Excel':0,
       'quotation_model_migration_applied':migration_applied,
       'RK_group_view_test':'PASS',
       'formal_PDF_prices_currently_published':published,
       'unpublished_machine_PDF_prices_exposed_to_quote_search':0,
       'real_PDF_successful_quote_reference_test':'BLOCKED_UNTIL_REAL_PDF_PRICE_PUBLICATION',
       'integrity':'PASS'}
    output=M.parent/'PDF-CONTRACT-GROUP-AND-QUOTATION-ACCEPTANCE.json'
    output.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(status,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
