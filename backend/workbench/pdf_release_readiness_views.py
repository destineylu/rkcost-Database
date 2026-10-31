"""Release readiness for PDF machine candidates; no automatic approval or permission grants."""
from django.contrib.auth.decorators import login_required
from django.contrib.auth import get_user_model
from django.conf import settings
from django.shortcuts import render
from django.views.decorators.http import require_GET
from backend.core.models import ContractVersion, SourceGrant, DocumentLinkRevision, PricePublication, Evidence, MachinePriceIntake, MachinePriceReleaseBatch
from .machine_catalog_views import DB,readonly,scoped_sources
from .pdf_page_attestation import DB as ATTESTATION_DB
from .pdf_row_reviews import REVIEWS as ROW_REVIEWS
from .v9_queue_store import permitted_sources
import sqlite3

@require_GET
@login_required(login_url='/login/')
def overview(request):
    scope=scoped_sources(request)
    db=readonly()
    try:
        if scope is None:
            allowed_pdf_shas={x[0] for x in db.execute('SELECT source_sha256 FROM verified_source_registry_links')}
        else:allowed_pdf_shas=scope
        if not allowed_pdf_shas:
            machine_count=0;review_first=0;source_count=0
        else:
            placeholders=','.join('?' for _ in allowed_pdf_shas);params=sorted(allowed_pdf_shas)
            source_count=db.execute('SELECT count(*) FROM verified_source_registry_links WHERE source_sha256 IN ('+placeholders+')',params).fetchone()[0]
            machine_count=db.execute('''SELECT count(*) FROM (
              SELECT source_sha256 FROM observations UNION ALL SELECT source_sha256 FROM supplemental_candidates)
              WHERE source_sha256 IN ('''+placeholders+')',params).fetchone()[0]
            review_first=db.execute("""SELECT count(*) FROM pdf_price_publication_preflight
              WHERE preflight_status='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT'
              AND source_sha256 IN ("""+placeholders+')',params).fetchone()[0]
        all_sources=db.execute('SELECT count(*) FROM verified_source_registry_links').fetchone()[0]
        machine_evidence_linked=db.execute('SELECT count(*) FROM machine_registry_row_evidence_links').fetchone()[0]
        all_review=db.execute("""SELECT count(*) FROM pdf_price_publication_preflight WHERE
            preflight_status='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT'""").fetchone()[0]
    finally:db.close()
    page_attestations=0
    if ATTESTATION_DB.is_file():
        conn=sqlite3.connect('file:'+ATTESTATION_DB.resolve().as_posix()+'?mode=ro',uri=True)
        try:
            if allowed_pdf_shas:
                page_attestations=conn.execute('SELECT count(*) FROM page_context_attestations WHERE source_sha IN ('+','.join('?' for _ in allowed_pdf_shas)+')',sorted(allowed_pdf_shas)).fetchone()[0]
        finally:conn.close()
    signed_first=signed_second=0
    if ROW_REVIEWS.is_file():
        conn=sqlite3.connect('file:'+ROW_REVIEWS.resolve().as_posix()+'?mode=ro',uri=True)
        try:
            signed_first=conn.execute("SELECT count(*) FROM signatures WHERE stage='first'").fetchone()[0]
            signed_second=conn.execute("SELECT count(*) FROM signatures WHERE stage='second'").fetchone()[0]
        finally:conn.close()
    pdf_contract_links=DocumentLinkRevision.objects.filter(occurrence__registry_namespace='pdf-price-corpus-source-v1').count()
    actual_formal_price_publications=PricePublication.objects.count()
    human_reviewed_pdf_evidence=Evidence.objects.filter(extraction_version='PDF-HUMAN-TWO-REVIEW-ROW-v1').count()
    users=get_user_model().objects.filter(is_active=True).exclude(username__startswith='system-')
    confirmed_contracts=ContractVersion.objects.filter(authority_state='confirmed',applicability_confirmed=True).count()
    contract_total=ContractVersion.objects.count()
    first_reviewers=users.filter(user_permissions__codename='review_v9_stage').distinct().count()
    second_reviewers=users.filter(user_permissions__codename='add_reviewdecision').distinct().count()
    price_publishers=users.filter(user_permissions__codename='publish_price').distinct().count()
    authority_signers=users.filter(user_permissions__codename='confirm_contract_authority').distinct().count()
    registry_grants=SourceGrant.objects.filter(user=request.user,can_review=True,revoked_at__isnull=True,
         occurrence__registry_namespace='pdf-price-corpus-source-v1').count()
    return render(request,'workbench/pdf_release_readiness.html',{
       'nav':'machine_catalog','all_sources':all_sources,'all_preflight':all_review,
       'scope_source_count':source_count,'scope_candidate_count':machine_count,
       'scope_preflight':review_first,'page_attestations':page_attestations,
       'registry_source_grants':registry_grants,
       'contract_total':contract_total,'confirmed_contracts':confirmed_contracts,
       'machine_evidence_linked':machine_evidence_linked,'pdf_contract_links':pdf_contract_links,
       'signed_first':signed_first,'signed_second':signed_second,
       'human_reviewed_pdf_evidence':human_reviewed_pdf_evidence,
       'formal_price_publications':actual_formal_price_publications,
       'structured_PDF_rows_registered':MachinePriceIntake.objects.count(),
       'release_batches_registered':MachinePriceReleaseBatch.objects.count(),
       'first_reviewers':first_reviewers,'second_reviewers':second_reviewers,
       'price_publishers':price_publishers,'authority_signers':authority_signers
    })
