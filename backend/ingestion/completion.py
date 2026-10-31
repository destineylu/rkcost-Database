"""Incremental receipts over original Registry tables; no new prices or approvals."""
import hashlib,json,re
from collections import Counter
from pathlib import Path
from django.db import transaction
from backend.core.models import (SourceAsset,SourceOccurrence,Evidence,NativeExcelSource,NativeExcelPriceCandidate,
    NativeExcelPartialPriceEvidence,ExcelPriceIntake,MachinePriceIntake,PriceEvidenceRelation,ExcelIntegrationRun)
from backend.core.validation import canonical_digest
from backend.ingestion.storage import reject_links

SCHEMA='RONGKE-FILE-COMPLETION-v1'
EXCEL={'.xlsx','.xls','.xlsm'}

def normalized_path(value):
    path=Path(value)
    if not path.is_absolute():path=Path(__file__).resolve().parents[2]/path
    return str(path.resolve()).casefold()

def verified_record(record,roots):
    path=Path(record['path']);reject_links(path)
    if not any(path.resolve().is_relative_to(root.resolve()) for root in roots):raise ValueError('source_outside_business_roots')
    stat=path.stat()
    if stat.st_size!=record['bytes'] or stat.st_mtime_ns!=record['mtime_ns']:raise ValueError('source_changed_since_inventory')
    if not re.fullmatch('[a-f0-9]{64}',record['sha256']):raise ValueError('invalid_source_sha256')
    # Inventory is from this task's streaming SHA audit. New Excel parser rehashes before reading.
    return path

def receipt_kind(suffix):
    if suffix in EXCEL:return 'EXCEL_PRICE_EXTRACTION_OR_EXISTING_LINK'
    if suffix=='.pdf':return 'PDF_EXISTING_EVIDENCE_OR_UNEXTRACTED_NO_NEW_OCR'
    if suffix in ('.doc','.docx','.rtf'):return 'CONTRACT_SOURCE_IDENTITY_PENDING'
    if suffix in ('.zip','.rar','.7z'):return 'ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED'
    if suffix in ('.dwg','.gbq6','.gbq7','.db'):return 'SPECIALIST_FORMAT_REGISTERED_NOT_PARSED'
    if suffix in ('.tmp','.bak','.dwl','.dwl2','.lck'):return 'TEMP_OR_BACKUP_SOURCE_NOT_PRICE'
    return 'SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED'

def ensure_excel(record,roots):
    path=verified_record(record,roots);sha=record['sha256']
    matches=list(NativeExcelSource.objects.filter(source_sha256=sha))
    exact=next((s for s in matches if (Path(s.original_root)/s.relative_path).resolve()==path.resolve()),None)
    if exact:return exact,False,matches
    root=next(r for r in roots if path.resolve().is_relative_to(r.resolve()))
    rel=str(path.relative_to(root));parts=path.relative_to(root).parts
    source=NativeExcelSource.objects.create(source_key=canonical_digest({'schema':SCHEMA,'path':str(path),'sha256':sha}),
        relative_path=rel,original_root=str(root),source_sha256=sha,size_bytes=record['bytes'],document_stage_candidate='OTHER',
        project_group_candidate=parts[-2] if len(parts)>1 else '项目待确认',contract_codes_candidate=';'.join(dict.fromkeys(re.findall(r'RK[-－][A-Z][-－][A-Z]+[-－]\d{4}[-－]\d+(?:-\d+)?',rel))),
        business_directory=parts[0][:120],building_hint='UNKNOWN',parser_version=SCHEMA,parsing_state='REGISTERED',
        findings={'source_inventory':SCHEMA,'business_identity_confirmed':False,'all_data_status':'UNAPPROVED_SOURCE_RECEIPT'})
    return source,True,matches

def link_existing(source,targets,legacy=False):
    for target in targets:
        right='NATIVE:'+str(target.pk)
        payload={'source_sha256':source.source_sha256,'same_content':True,'business_identity_confirmed':False,'approval':False}
        PriceEvidenceRelation.objects.get_or_create(relation_key=canonical_digest({'schema':SCHEMA,'left':str(source.pk),'right':right}),
            defaults={'left_kind':'SOURCE','left_key':str(source.pk),'right_kind':'SOURCE','right_key':right,
                'relation':'IDENTICAL_FILE_CONTENT','confidence':__import__('decimal').Decimal('1.0000'),'basis':payload,'rule_version':SCHEMA})
    if legacy:
        PriceEvidenceRelation.objects.get_or_create(relation_key=canonical_digest({'schema':SCHEMA,'left':str(source.pk),'legacy':source.source_sha256}),
            defaults={'left_kind':'SOURCE','left_key':str(source.pk),'right_kind':'EXCEL_FILE','right_key':source.source_sha256,
                'relation':'IDENTICAL_FILE_CONTENT','confidence':__import__('decimal').Decimal('1.0000'),
                'basis':{'source_sha256':source.source_sha256,'original_rows_reused':True,'approval':False},'rule_version':SCHEMA})

def register_files(records,roots):
    """Bulk original-source receipts, never grants/signature/controlled-copy confirmation."""
    records=[r for r in records if not r.get('error')];counts=Counter()
    for r in records:verified_record(r,roots)
    assets={a.sha256:a for a in SourceAsset.objects.all()}
    with transaction.atomic():
        new=[]
        for r in records:
            if r['sha256'] not in assets:
                a=SourceAsset(sha256=r['sha256'],size_bytes=r['bytes'],extension=r['suffix'] or '.unknown');assets[a.sha256]=a;new.append(a)
        SourceAsset.objects.bulk_create(new,batch_size=400);counts['assets_added']=len(new)
        existing={(normalized_path(o.original_path),o.asset_id):o for o in SourceOccurrence.objects.all()};occurrences=[];mapped=[]
        for r in records:
            a=assets[r['sha256']];identity=(normalized_path(r['path']),a.pk);occurrence=existing.get(identity)
            if occurrence is None:
                occurrence=SourceOccurrence(asset=a,registry_namespace=SCHEMA,registry_id=canonical_digest({'path':r['path'],'sha256':r['sha256']}),original_path=r['path'])
                existing[identity]=occurrence;occurrences.append(occurrence)
            mapped.append((r,occurrence))
        SourceOccurrence.objects.bulk_create(occurrences,batch_size=300);counts['occurrences_added']=len(occurrences)
        present=set(Evidence.objects.filter(extraction_version=SCHEMA).values_list('occurrence_id',flat=True));proofs=[]
        for r,o in mapped:
            if o.pk in present:continue
            proofs.append(Evidence(occurrence=o,key='file-inventory',locator={'kind':'file'},locator_raw=r['path'],
                extraction_method='file_inventory_only',extraction_version=SCHEMA,
                raw_observation={'extraction_state':'inventory_only_not_parsed','path':r['path'],'sha256':r['sha256'],'bytes':r['bytes'],
                    'status':receipt_kind(r['suffix']),'content_extracted':False,'business_approved':False,'controlled_copy_created':False}))
            present.add(o.pk)
        Evidence.objects.bulk_create(proofs,batch_size=250);counts['file_evidence_added']=len(proofs)
    return counts

def execute(records,roots,progress=lambda x:None):
    counts=register_files(records,roots);errors=[]
    legacy=set(ExcelPriceIntake.objects.values_list('source_sha256',flat=True));legacy_sources={}
    from backend.ingestion.native_excel_integration import ingest_source
    for i,record in enumerate(r for r in records if r.get('suffix') in EXCEL):
        try:
            source,created,matches=ensure_excel(record,roots);counts['excel_paths_registered' if created else 'excel_paths_existing']+=1
            if not created:continue
            if Path(record['path']).name.startswith('~$'):
                counts['temporary_workbook_not_parsed']+=1;continue
            if matches or source.source_sha256 in legacy:
                link_existing(source,matches,source.source_sha256 in legacy);counts['excel_duplicates_linked']+=1;continue
            run=ingest_source(source);counts['new_content_parsed']+=1;counts['new_complete_rows']+=run.complete_rows;counts['new_partial_rows']+=run.partial_rows
            counts['parse_status:'+run.status]+=1
            if run.status=='ERROR':errors.append({'source_id':str(source.pk),'path':record['path'],'issue':run.findings})
            if counts['new_content_parsed']%10==0:progress(dict(counts))
        except Exception as exc:errors.append({'path':record['path'],'error_type':type(exc).__name__,'error':str(exc)[:300]})
    # The existing controlled profile extracts true unit rates with no invented work quantity.
    from backend.pricing import framework_unit_rates as units
    source=NativeExcelSource.objects.filter(source_sha256='abba365b4484b697c2b6ea5d1eeb37a5cda049cd9b72a988ae9a4753bb774242').order_by('created_at').first()
    if source:
        try:
            rows=units.preview(source)
            if len(rows)!=235 or any(r.technical_error for r in rows):raise ValueError('framework_unit_rate_profile_requires_review')
            before=NativeExcelPartialPriceEvidence.objects.filter(source=source,evidence_kind=units.EVIDENCE_KIND).count()
            with transaction.atomic():units.materialize(source,[str(r.pk) for r in rows])
            counts['framework_unit_rate_evidence_added']=235-before
            counts['framework_unit_rate_existing']=before
        except Exception as exc:errors.append({'source_id':str(source.pk),'error_type':type(exc).__name__,'error':str(exc)[:300]})
    return dict(counts),errors

def coverage(records):
    from django.db.models import Count
    full={x['source__source_sha256']:x['n'] for x in NativeExcelPriceCandidate.objects.values('source__source_sha256').annotate(n=Count('pk'))}
    partial={x['source__source_sha256']:x['n'] for x in NativeExcelPartialPriceEvidence.objects.values('source__source_sha256').annotate(n=Count('pk'))}
    legacy={x['source_sha256']:x['n'] for x in ExcelPriceIntake.objects.values('source_sha256').annotate(n=Count('pk'))}
    pdf={x['source_sha256']:x['n'] for x in MachinePriceIntake.objects.values('source_sha256').annotate(n=Count('pk'))}
    sources={}
    for source in NativeExcelSource.objects.all():sources.setdefault(source.source_sha256,[]).append(source)
    registered={(normalized_path(o.original_path),o.asset.sha256) for o in SourceOccurrence.objects.select_related('asset')};result=[]
    for r in records:
        sha=r.get('sha256','');linked=sources.get(sha,[]);status=receipt_kind(r.get('suffix',''))
        if r.get('suffix') in EXCEL:
            status='EXTRACTED_PENDING_BUSINESS_REVIEW' if full.get(sha,0)+partial.get(sha,0)+legacy.get(sha,0) else 'REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW'
        if Path(r['path']).name.startswith('~$'):status='TEMPORARY_OFFICE_LOCK_FILE_NOT_PRICE'
        result.append({**r,'registry_present':(normalized_path(r['path']),sha) in registered,'technical_status':status,
            'native_source_ids':[str(x.pk) for x in linked],'native_complete_rows':full.get(sha,0),'partial_rows':partial.get(sha,0),
            'legacy_excel_rows':legacy.get(sha,0),'pdf_rows':pdf.get(sha,0),'business_approved':False})
    return result
