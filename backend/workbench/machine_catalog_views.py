"""Read-only, staff-only machine cost data. Never treated as approved historical prices."""
import sqlite3
from pathlib import Path
from django.contrib.auth.decorators import login_required,permission_required
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import render,redirect
from django.views.decorators.http import require_GET,require_POST

DB=Path(__file__).resolve().parents[2]/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
BASE_SQL="""(
 SELECT 'draft' AS kind,draft_id AS record_id,source_id,page,item_name,specification,unit,
 quantity,unit_price,amount,arithmetic_status,'原始机器草稿' AS provenance,0 AS has_repair,source_sha256,
 (SELECT preflight_status FROM pdf_price_publication_preflight WHERE kind='draft' AND record_id=draft_id) AS preflight_status
 FROM observations
 UNION ALL
 SELECT 'supplement',s.candidate_id,s.source_id,s.page,s.item_name,'',s.unit,
 s.quantity,s.unit_price,s.amount,s.numeric_status,'潜在漏提（待核）',
 CASE WHEN r.candidate_id IS NULL THEN 0 ELSE 1 END,s.source_sha256,
 (SELECT preflight_status FROM pdf_price_publication_preflight WHERE kind='supplement' AND record_id=s.candidate_id)
 FROM supplemental_candidates s LEFT JOIN proposed_field_repairs r ON r.candidate_id=s.candidate_id
)"""
QUARANTINE_SQL="""(
 SELECT 'quarantine' AS kind,candidate_id AS record_id,source_id,page,item_hint AS item_name,
 '' AS specification,'' AS unit,quantity,unit_price,printed_amount AS amount,
 machine_match_category AS arithmetic_status,'其他价格列/重复假设（隔离）' AS provenance,0 AS has_repair,source_sha256,'MACHINE_PREFLIGHT_HOLD' AS preflight_status
 FROM quarantined_price_hypotheses
)"""

def scoped_sources(request):
    """Use existing V9 grants or explicit Registry SourceGrant; no implicit all-PDF access."""
    if getattr(settings,'WORKBENCH_MODE','demo')!='registry':
        raise Http404('Registry only')
    if request.user.is_staff:
        return None
    review_perm=request.user.has_perm('core.review_v9_stage')
    independent_perm=request.user.has_perm('core.add_reviewdecision')
    publish_perm=request.user.has_perm('core.publish_price')
    link_perm=request.user.has_perm('core.add_catalogchange')
    if not (review_perm or independent_perm or publish_perm or link_perm):
        raise PermissionDenied('PDF source-review permission required')
    from .v9_queue_store import permitted_sources
    from backend.core.models import SourceGrant
    allowed=permitted_sources(request.user.pk) if review_perm else set()
    registry_shas=SourceGrant.objects.filter(user=request.user,can_review=True,
        revoked_at__isnull=True,occurrence__registry_namespace='pdf-price-corpus-source-v1')        .values_list('occurrence__asset__sha256',flat=True)
    allowed.update(registry_shas)
    if not allowed:raise PermissionDenied('No assigned PDF sources')
    return allowed

def append_acl(conditions,params,allowed):
    if allowed is not None:
        conditions.append('source_id IS NOT NULL AND source_sha256 IN ('+','.join('?' for _ in allowed)+')')
        params.extend(sorted(allowed))

def readonly():
    if not DB.is_file():raise Http404
    db=sqlite3.connect('file:'+DB.resolve().as_posix()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    return db

@require_GET
@login_required(login_url='/login/')
def index(request):
    allowed=scoped_sources(request)
    q=request.GET.get('q','')[:100].strip()
    source=request.GET.get('source','')[:30].strip()
    kind=request.GET.get('kind','all')[:20]
    if kind not in ('all','draft','supplement','quarantine','repair','preflight'):kind='all'
    if not DB.is_file():
        return render(request,'workbench/machine_catalog.html',{'missing':True,'nav':'machine_catalog'},status=503)
    db=readonly()
    try:
        union=QUARANTINE_SQL if kind=='quarantine' else BASE_SQL
        conditions=[];params=[]
        if q:
            conditions.append('(item_name LIKE ? OR specification LIKE ?)')
            params.extend(['%'+q+'%','%'+q+'%'])
        if source:
            conditions.append('source_id=?');params.append(source)
        if kind in ('draft','supplement'):
            conditions.append('kind=?');params.append(kind)
        elif kind=='repair':conditions.append('has_repair=1')
        elif kind=='preflight':conditions.append("preflight_status='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT'")
        append_acl(conditions,params,allowed)
        where=' WHERE '+' AND '.join(conditions) if conditions else ''
        total=db.execute('SELECT count(*) FROM '+union+where,params).fetchone()[0]
        page=Paginator(range(total),30).get_page(request.GET.get('page'))
        sql='SELECT kind,record_id,source_id,source_sha256,page,item_name,specification,unit,quantity,unit_price,amount,arithmetic_status,provenance,has_repair,preflight_status FROM '+union+where+' ORDER BY source_id,page,record_id LIMIT 30 OFFSET ?'
        rows=[dict(x) for x in db.execute(sql,params+[(page.number-1)*30])]
        if allowed is None:
            counts=dict(original=db.execute('SELECT count(*) FROM observations').fetchone()[0],
                supplemental=db.execute('SELECT count(*) FROM supplemental_candidates').fetchone()[0],
                quarantine=db.execute('SELECT count(*) FROM quarantined_price_hypotheses').fetchone()[0],
                repairs=db.execute('SELECT count(*) FROM proposed_field_repairs').fetchone()[0])
        else:
            scope='('+','.join('?' for _ in allowed)+')'
            args=sorted(allowed)
            counts=dict(original=db.execute('SELECT count(*) FROM observations WHERE source_sha256 IN '+scope,args).fetchone()[0],
                supplemental=db.execute('SELECT count(*) FROM supplemental_candidates WHERE source_sha256 IN '+scope,args).fetchone()[0],
                quarantine=db.execute('SELECT count(*) FROM quarantined_price_hypotheses WHERE source_sha256 IN '+scope,args).fetchone()[0],
                repairs=db.execute('SELECT count(*) FROM proposed_field_repairs WHERE candidate_id IN (SELECT candidate_id FROM supplemental_candidates WHERE source_sha256 IN '+scope+')',args).fetchone()[0])
    finally:db.close()
    return render(request,'workbench/machine_catalog.html',{'rows':rows,'page':page,'total':total,
        'q':q,'source':source,'kind':kind,'counts':counts,'nav':'machine_catalog'})

@require_GET
@login_required(login_url='/login/')
def detail(request,kind,record_id):
    allowed=scoped_sources(request)
    routes={'draft':('observations','draft_id'),'supplement':('supplemental_candidates','candidate_id'),
            'quarantine':('quarantined_price_hypotheses','candidate_id')}
    if kind not in routes:raise Http404
    table,key=routes[kind]
    db=readonly()
    try:
        row=db.execute(f'SELECT * FROM {table} WHERE {key}=?',(record_id,)).fetchone()
        if row is None or (allowed is not None and row['source_sha256'] not in allowed):raise Http404
        quality=db.execute('SELECT * FROM record_quality WHERE record_kind=? AND record_id=?',(kind,record_id)).fetchone()
        repair=db.execute('SELECT * FROM proposed_field_repairs WHERE candidate_id=?',(record_id,)).fetchone() if kind=='supplement' else None
        numeric_repair=db.execute('SELECT * FROM proposed_numeric_repairs WHERE draft_id=?',(record_id,)).fetchone() if kind=='draft' else None
        hash_check=db.execute('SELECT source_sha256,source_bytes,checked_utc,status FROM source_hash_rechecks WHERE source_sha256=?',(row['source_sha256'],)).fetchone()
        machine_registry_proof=db.execute('SELECT evidence_uuid,source_occurrence_uuid,extraction_kind FROM machine_registry_row_evidence_links WHERE kind=? AND record_id=?',(kind,record_id)).fetchone() if kind in ('draft','supplement') else None
    finally:db.close()
    return render(request,'workbench/machine_catalog_detail.html',{'entry':dict(row),
        'quality':dict(quality) if quality else None,'repair':dict(repair) if repair else None,
        'numeric_repair':dict(numeric_repair) if numeric_repair else None,
        'hash_check':dict(hash_check) if hash_check else None,'machine_registry_proof':dict(machine_registry_proof) if machine_registry_proof else None,'kind':kind,'record_id':record_id,'nav':'machine_catalog'})

@require_GET
@login_required(login_url='/login/')
def source_pages(request):
    allowed=scoped_sources(request)
    db=readonly()
    try:
        where=[];params=[]
        append_acl(where,params,allowed)
        if request.GET.get('source'):
            where.append('source_id=?');params.append(request.GET['source'][:30])
        sql="SELECT source_sha256,source_id,page,count(*) AS item_count,sum(has_repair) AS repairs,sum(CASE WHEN preflight_status='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' THEN 1 ELSE 0 END) AS review_priority_count FROM "+BASE_SQL
        if where:sql+=' WHERE '+' AND '.join(where)
        sql+=' GROUP BY source_sha256,source_id,page ORDER BY review_priority_count DESC,source_id,page'
        all_rows=[dict(x) for x in db.execute(sql,params)]
        page=Paginator(all_rows,30).get_page(request.GET.get('page'))
    finally:db.close()
    return render(request,'workbench/machine_source_pages.html',{'page':page,'source':request.GET.get('source','')[:30],
        'total_pages':len(all_rows),'nav':'machine_catalog'})

@require_GET
@login_required(login_url='/login/')
def source_page(request,sha,page):
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    db=readonly()
    try:
        rows=[dict(x) for x in db.execute('SELECT kind,record_id,source_id,source_sha256,page,item_name,specification,unit,quantity,unit_price,amount,provenance,has_repair,preflight_status FROM '+BASE_SQL+' WHERE source_sha256=? AND page=? ORDER BY CASE WHEN preflight_status="MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT" THEN 0 ELSE 1 END,kind,record_id',(sha,page))]
        if not rows:raise Http404
        recheck=db.execute('SELECT status,checked_utc FROM source_hash_rechecks WHERE source_sha256=?',(sha,)).fetchone()
        auto_rows={(r['kind'],r['record_id']):dict(r) for r in db.execute('SELECT kind,record_id,disposition,source_check_state,source_matched_numeric_count,flags_json FROM v31_automated_row_risk WHERE source_sha256=? AND page=?',(sha,page))}
        page_review=db.execute('SELECT page_recall_action,p0_p1_source_recall,exceptions FROM v31_page_review_packets WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
        detailed_gpu=db.execute('SELECT * FROM v45_page_name_unit_auto_audit WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
        detailed_col=db.execute('SELECT * FROM v45_page_column_role_audit WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
    finally:db.close()
    from .pdf_page_attestation import read,PRICE_STAGES
    from .pdf_row_reviews import page_status
    statuses=page_status(sha,page)
    attestations=read(sha,page)
    from backend.core.models import ContractVersion,SourceOccurrence
    from backend.catalog.linking import current_link
    from backend.catalog.authority import readable
    from uuid import uuid4
    can_propose=request.user.has_perm('core.add_catalogchange')
    contract_choices=[c for c in ContractVersion.objects.select_related('cluster').all()
                      if readable(request.user,c)] if can_propose else []
    occurrence=SourceOccurrence.objects.filter(registry_namespace='pdf-price-corpus-source-v1',asset__sha256=sha).first()
    association=current_link(occurrence.id) if occurrence else None
    for r in rows:
        risk=auto_rows.get((r['kind'],r['record_id']),{})
        r['auto_disposition']=risk.get('disposition','NO_AUTOMATED_RISK_SCORE')
        r['auto_source_check']=risk.get('source_check_state','NO_AUTOMATED_SOURCE_CHECK')
        r['auto_risk_flags']=', '.join(__import__('json').loads(risk['flags_json'])[:8]) if risk else ''
        r['review_token']=r['kind']+'|'+r['record_id']
        r['review_status']=statuses.get((r['kind'],r['record_id']),'')
        r['first_ready']=r['preflight_status']=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' and not ('first' in r['review_status'])
        r['second_ready']=r['preflight_status']=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' and ('first' in r['review_status']) and not ('second' in r['review_status'])
        r['can_select']=((r['first_ready'] and request.user.has_perm('core.review_v9_stage')) or
                         (r['second_ready'] and request.user.has_perm('core.add_reviewdecision')))
    return render(request,'workbench/machine_source_page.html',{'rows':rows,'sha':sha,'page_no':page,
        'attestations':attestations,'price_stages':PRICE_STAGES.items(),
        'can_propose_pdf_link':bool(can_propose and contract_choices and (association is None or association.state=='candidate')),
        'association':association,'contract_choices':contract_choices,
        'association_request_key':str(uuid4()),
        'can_attest':(request.user.has_perm('core.review_v9_stage') or
                      request.user.has_perm('core.add_reviewdecision')),
        'can_first_sign':request.user.has_perm('core.review_v9_stage'),
        'can_second_sign':request.user.has_perm('core.add_reviewdecision'),
        'page_auto_review':dict(page_review) if page_review else None,
        'detailed_gpu':dict(detailed_gpu) if detailed_gpu else None,
        'detailed_col':dict(detailed_col) if detailed_col else None,
        'source_id':rows[0]['source_id'],'priority_count':sum(r['preflight_status']=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT' for r in rows),'recheck':dict(recheck) if recheck else None,'nav':'machine_catalog'})

@require_GET
@login_required(login_url='/login/')
def original_source_pdf(request,sha):
    import hashlib
    from django.http import FileResponse
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    db=readonly()
    try:
        row=db.execute('SELECT source_file FROM record_quality WHERE source_sha256=? LIMIT 1',(sha,)).fetchone()
        recheck=db.execute('SELECT status FROM source_hash_rechecks WHERE source_sha256=?',(sha,)).fetchone()
    finally:db.close()
    if not row or not recheck or recheck['status']!='SHA256_RECHECK_MATCH':raise Http404
    root=Path(__file__).resolve().parents[2]
    doc=Path(row['source_file']).resolve()
    if not doc.is_relative_to(root) or not doc.is_file() or doc.suffix.lower()!='.pdf' or doc.is_symlink():raise Http404
    h=hashlib.sha256()
    with doc.open('rb') as fh:
        for buf in iter(lambda:fh.read(4*1024*1024),b''):h.update(buf)
    if h.hexdigest()!=sha:raise Http404
    return FileResponse(doc.open('rb'),content_type='application/pdf',as_attachment=False,filename='source-'+sha[:16]+'.pdf')

@require_POST
@login_required(login_url='/login/')
def attest_source_page(request,sha,page):
    if not (request.user.has_perm('core.review_v9_stage') or request.user.has_perm('core.add_reviewdecision')):
        raise PermissionDenied('Independent PDF source-review permission required')
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    db=readonly()
    try:
        rows=[dict(x) for x in db.execute('SELECT kind,record_id,source_id,source_sha256,page,item_name,unit,quantity,unit_price,amount FROM '+BASE_SQL+' WHERE source_sha256=? AND page=? ORDER BY CASE WHEN preflight_status="MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT" THEN 0 ELSE 1 END,kind,record_id',(sha,page))]
        if not rows:raise Http404
    finally:db.close()
    # A human POST is not itself proof of the original page. Check the current PDF hash again.
    pdf_response=original_source_pdf(request,sha)
    pdf_response.close()
    from .pdf_page_attestation import attest
    try:
        result=attest(sha=sha,source_id=rows[0]['source_id'],page=page,reviewer_id=request.user.pk,rows=rows,
            contract_reference=request.POST.get('contract_reference',''),price_stage=request.POST.get('price_stage',''),
            business_context=request.POST.get('business_context',''),
            inspected_original_page=request.POST.get('inspected_original_page')=='yes',
            confirmed_same_scope=request.POST.get('confirmed_same_scope')=='yes')
    except ValueError as exc:
        return render(request,'workbench/error.html',{'message':'整页业务背景未保存：'+str(exc)},status=409)
    from django.contrib import messages
    messages.success(request,'已保存本页合同背景与价格阶段核对留痕；尚未确认任何单条历史价格。')
    return redirect('workbench:machine_source_page',sha=sha,page=page)

@require_GET
@login_required(login_url='/login/')
def controlled_source_pdf(request,sha):
    """Serve the SHA-verified controlled PDF copy, never an unchecked filesystem path."""
    from django.http import FileResponse
    from backend.core.models import SourceAsset,SourceOccurrence,Evidence
    from backend.ingestion.storage import LocalStorage,IngestionError
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    db=readonly()
    try:
        row=db.execute('''SELECT l.source_asset_id,l.source_occurrence_id,l.whole_pdf_evidence_id,
                   l.verified_storage_key,s.source_bytes
                   FROM verified_source_registry_links l JOIN source_hash_rechecks s
                   ON s.source_sha256=l.source_sha256 WHERE l.source_sha256=? AND s.status='SHA256_RECHECK_MATCH' ''',(sha,)).fetchone()
    finally:db.close()
    if not row:raise Http404
    asset=SourceAsset.objects.filter(pk=row['source_asset_id'],sha256=sha,verified_sha256=sha,
                                     storage_key=row['verified_storage_key']).first()
    if not asset or asset.size_bytes!=row['source_bytes'] or not SourceOccurrence.objects.filter(
           pk=row['source_occurrence_id'],asset=asset,registry_namespace='pdf-price-corpus-source-v1').exists() or not Evidence.objects.filter(
           pk=row['whole_pdf_evidence_id'],occurrence_id=row['source_occurrence_id'],key='whole-original').exists():
        raise Http404
    try:stream=LocalStorage(settings.WORKBENCH_ROOT/'evidence').open_verified(asset.storage_key,sha,asset.size_bytes)
    except (IngestionError,OSError):raise Http404
    return FileResponse(stream,content_type='application/pdf',as_attachment=False,
                        filename='controlled-'+sha[:16]+'.pdf')

@require_POST
@login_required(login_url='/login/')
def sign_page_rows(request,sha,page):
    """Explicit human confirmation for selected rows; never formal price publication."""
    allowed=scoped_sources(request)
    if allowed is not None and sha not in allowed:raise Http404
    if request.POST.get('examined_pdf')!='yes':
        return render(request,'workbench/error.html',{'message':'必须本人查看整页受控PDF后才能签署'},status=400)
    stage=request.POST.get('stage')
    if stage not in ('first','second'):
        return render(request,'workbench/error.html',{'message':'不允许的审核阶段'},status=400)
    if not request.user.has_perm('core.review_v9_stage' if stage=='first' else 'core.add_reviewdecision'):
        raise PermissionDenied('No independent reviewer permission')
    chosen=request.POST.getlist('selected')
    items=[]
    for item in chosen:
        if '|' not in item:raise Http404
        kind,identifier=item.split('|',1)
        if kind not in ('draft','supplement') or not identifier:raise Http404
        items.append((kind,identifier))
    from .pdf_row_reviews import sign
    # Explicitly recheck controlled source bytes as the evidence for this decision.
    response=controlled_source_pdf(request,sha)
    response.close()
    try:
        outcome=sign(actor=request.user,stage=stage,sha=sha,page=page,selected=items,
            reason=request.POST.get('reason',''))
    except (ValueError,sqlite3.Error) as err:
        return render(request,'workbench/error.html',{'message':'未保存审核决议：'+str(err)},status=409)
    from django.contrib import messages
    messages.success(request,f"保存了{outcome['new_signatures']}条{'来源人工核对' if stage=='first' else '独立二审'}记录；未正式发布历史单价。")
    if stage=='second':
        # Idempotent evidence bridge after real second signature. Registry evidence
        # remains a *reviewed transcription*, not a published historical price.
        from .pdf_review_evidence_bridge import bridge
        created=0
        blockers=set()
        for kind,identifier in items:
            try:
                result=bridge(kind,identifier)
                created+=int(result.get('created',False))
                blockers.update(result.get('blockers',[]))
            except (ValueError,sqlite3.Error,OSError) as error:
                blockers.add('EVIDENCE_BRIDGE_NEEDS_RETRY')
        if created:
            messages.success(request,f'另有{created}条已具备双人签署与来源权限的PDF复核证据写入Registry；尚非正式价格发布。')
        if blockers:
            messages.warning(request, 'PDF reviewed evidence blocked: '+', '.join(sorted(blockers))+'. Signatures remain saved; rerun evidence bridge after resolving blockers.')
    return redirect('workbench:machine_source_page',sha=sha,page=page)
