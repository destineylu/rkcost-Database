"""HTTP uses these projections/commands; browser fields never supply authority."""
import copy
import re
import uuid
from pathlib import PurePosixPath
from django.db import transaction
from backend.core.models import (DocumentLinkRevision,ContractVersion,Evidence,SourceGrant,CatalogChange,SourceOccurrence)
from backend.catalog.policy import fresh_actor,required_occurrences,has_review_grants
from backend.catalog.linking import current_link,change_links,undo_change
from backend.catalog.identity import compare_identities
from backend.ingestion.storage import IngestionError
from .labels import STATES,ROLES,REASONS,FIELDS,issue_label

def authorized_revision(actor,revision_id):
    actor=fresh_actor(actor)
    try:row=DocumentLinkRevision.objects.select_related('occurrence__asset','contract__primary_evidence','cluster','change__actor').get(pk=uuid.UUID(str(revision_id)))
    except (ValueError,TypeError,AttributeError,DocumentLinkRevision.DoesNotExist):raise IngestionError('catalog_unavailable') from None
    grants=set(SourceGrant.objects.filter(user=actor,user__is_active=True,revoked_at__isnull=True).values_list('occurrence_id',flat=True)) if actor else set()
    if not required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids)<=grants:raise IngestionError('catalog_unavailable')
    return row

def visible_rows(actor):
    actor=fresh_actor(actor)
    if not actor:return []
    grants=set(SourceGrant.objects.filter(user=actor,user__is_active=True,revoked_at__isnull=True).values_list('occurrence_id',flat=True))
    rows=[]
    for row in DocumentLinkRevision.objects.filter(next_revision__isnull=True,occurrence_id__in=grants).select_related('occurrence__asset','contract__primary_evidence','cluster','change__actor').order_by('occurrence__registry_id'):
        if required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids)<=grants:rows.append(row)
    return rows

def projection(row):
    return {'id':str(row.id),'source_id':row.occurrence.registry_id,
        'filename':PurePosixPath(row.occurrence.original_path.replace('\\','/')).name,
        'contract_id':str(row.contract_id) if row.contract_id else '',
        'case':row.cluster.name if row.cluster else '尚未确定','case_key':row.cluster.key if row.cluster else '',
        'role':ROLES[row.relation_kind],'state':row.state,'state_label':STATES[row.state],
        'revision':row.revision,'created_at':row.created_at,
        'reasons':[REASONS.get(v,'关联线索：'+v) for v in row.reasoning.get('reasons',[])],
        'blockers':[{'code':v,'label':issue_label(v)} for v in row.reasoning.get('blockers',[])],
        'authority_confirmed':bool(row.contract and row.contract.authority_state=='confirmed')}

def evidence_order(proof):
    # Numeric paragraph/cell/page identifiers retain reading order (2 before 10).
    return (proof.locator['kind']=='file',tuple((1,int(v)) if v.isdigit() else (0,v.casefold())
        for v in re.split(r'(\d+)',proof.locator_raw)))

def evidence_projection(proof):
    locator=proof.locator
    position=(f"PDF 第{locator['page']}页" if locator['kind']=='pdf' else locator['block'] if locator['kind']=='body' else
        locator['worksheet']+' · '+locator['cell_range'] if locator['kind']=='excel' else '整个原件（不能作为字段确认依据）')
    if proof.extraction_method=='local_ocr_candidate':position+=' · '+proof.locator_raw
    return {'id':str(proof.id),'source_id':proof.occurrence.registry_id,'position':position,
        'text':proof.raw_text,'version':proof.extraction_version,'method':proof.extraction_method,
        'state':proof.raw_observation.get('extraction_state','未单独确认'),
        'pdf':proof.occurrence.asset.extension.lower()=='.pdf','page':locator.get('page',1),
        'row_preview':proof.extraction_method=='local_ocr_candidate','sha256':proof.occurrence.asset.sha256}

def contract_navigation(actor,contract_id):
    """Navigate to the exact associated version, only with its full source grants."""
    from backend.catalog.authority import readable,checked_version
    if not contract_id:return None
    try:
        version=ContractVersion.objects.select_related('primary_evidence__occurrence__asset').filter(pk=uuid.UUID(str(contract_id))).first()
        if not version or not readable(actor,version):return None
        checked_version(version)
    except (IngestionError,ValueError,TypeError,AttributeError):return None
    return {'id':str(version.id),'version':version.version,
        'state':'适用性已确认' if version.applicability_confirmed else '仅身份已确认' if version.authority_state=='confirmed' else '待核候选'}

def review_targets(actor):
    actor=fresh_actor(actor)
    if not actor:return []
    return [c for c in ContractVersion.objects.select_related('primary_evidence__occurrence','cluster').order_by('cluster__key','version')
        if c.primary_evidence_id and has_review_grants(actor,{c.primary_evidence.occurrence_id})]

def execute_change(actor,payload):
    """Lock/reload baseline, carry blockers/proofs, build all authority fields server-side."""
    if not isinstance(payload,dict) or set(payload)-{'revision_ids','expected_ids','operation','target_ids','relation_kinds','reason','idempotency_key','resolutions'}:
        raise IngestionError('catalog_invalid_request')
    ids=payload.get('revision_ids');operation=payload.get('operation');reason=payload.get('reason')
    if not isinstance(ids,list) or not 1<=len(ids)<=30 or any(not isinstance(v,str) for v in ids) or len(set(ids))!=len(ids):raise IngestionError('catalog_invalid_request')
    if operation not in ['relink','merge','split','retract','confirm']:raise IngestionError('catalog_invalid_operation')
    if not isinstance(reason,str) or not reason.strip():raise IngestionError('catalog_reason_required')
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm('core.add_catalogchange'):raise IngestionError('catalog_unavailable')
    with transaction.atomic():
        revisions=[authorized_revision(actor,i) for i in ids]
        list(SourceOccurrence.objects.select_for_update().filter(pk__in=[r.occurrence_id for r in revisions]).order_by('id'))
        expected=payload.get('expected_ids',ids)
        if not isinstance(expected,list) or expected!=ids:raise IngestionError('catalog_invalid_request')
        entries=[]
        for n,row in enumerate(revisions):
            target_ids=payload.get('target_ids',[]);kinds=payload.get('relation_kinds',[])
            if not isinstance(target_ids,list) or not isinstance(kinds,list):raise IngestionError('catalog_invalid_request')
            target_id=target_ids[n] if n<len(target_ids) else (str(row.contract_id) if row.contract_id else '')
            kind=kinds[n] if n<len(kinds) else row.relation_kind
            contract=None
            if target_id:
                try:contract=ContractVersion.objects.select_related('cluster','primary_evidence__occurrence').get(pk=uuid.UUID(str(target_id)))
                except (ValueError,TypeError,AttributeError,ContractVersion.DoesNotExist):raise IngestionError('catalog_unavailable') from None
                if not contract.primary_evidence_id or not has_review_grants(actor,{contract.primary_evidence.occurrence_id}):raise IngestionError('catalog_unavailable')
            if operation in ['merge','split','confirm'] and not contract:raise IngestionError('catalog_exact_contract_required')
            state='confirmed' if operation=='confirm' else 'retracted' if operation=='retract' else 'candidate' if contract else 'unknown'
            reasoning=copy.deepcopy(row.reasoning)
            reasoning['reasons']=['user_relink'];reasoning['authority_confirmed']=False
            if contract:
                anchor=current_link(contract.primary_evidence.occurrence_id)
                identity=reasoning.get('observations',[])
                if row.occurrence.asset.extension in ['.xlsx','.xlsm','.xls']:
                    identity=[o for o in identity if o['field']!='project_title']
                comparison=compare_identities(identity,anchor.reasoning.get('observations',[]) if anchor else [])
                reasoning['blockers']=sorted(set(reasoning.get('blockers',[]))|set(comparison['conflicts']))
            # Keep source proofs; replace old target pointers without propagating
            # its identity observations into another contract's source context.
            own_proofs=list(Evidence.objects.filter(pk__in=row.evidence_ids,occurrence_id=row.occurrence_id))
            proof_ids=[str(p.id) for p in own_proofs]
            if contract:proof_ids.append(str(contract.primary_evidence_id))
            resolutions=payload.get('resolutions',{})
            if not isinstance(resolutions,dict):raise IngestionError('catalog_invalid_request')
            if operation=='confirm':
                loaded={}
                for issue in reasoning.get('blockers',[]):
                    value=resolutions.get(str(row.id),{}).get(issue) if isinstance(resolutions.get(str(row.id),{}),dict) else None
                    if not isinstance(value,dict) or set(value)!={'reason','evidence_id'}:raise IngestionError('catalog_resolution_required')
                    try:resolution_proof=Evidence.objects.get(pk=uuid.UUID(str(value['evidence_id'])))
                    except (ValueError,TypeError,AttributeError,Evidence.DoesNotExist):raise IngestionError('catalog_unavailable') from None
                    if resolution_proof.occurrence_id not in {row.occurrence_id,contract.primary_evidence.occurrence_id}:
                        raise IngestionError('catalog_unavailable')
                    proof_ids.append(str(resolution_proof.id))
                    loaded[issue]=value
                reasoning['resolutions']=loaded
            entries.append({'occurrence_id':str(row.occurrence_id),'expected_revision_id':str(row.id),
                'cluster_id':str(contract.cluster_id) if contract else None,'contract_id':str(contract.id) if contract else None,
                'relation_kind':kind,'state':state,'reasoning':reasoning,'evidence_ids':sorted(set(proof_ids))})
        # The underlying service checks source + old/new context grants atomically.
        return change_links(entries=entries,actor=actor,operation=operation,reason=reason,idempotency_key=payload.get('idempotency_key'))

def execute_undo(actor,change_id,*,reason,idempotency_key):
    actor=fresh_actor(actor)
    try:change=CatalogChange.objects.get(pk=uuid.UUID(str(change_id)))
    except (ValueError,TypeError,AttributeError,CatalogChange.DoesNotExist):raise IngestionError('catalog_unavailable') from None
    for row in change.revisions.all():authorized_revision(actor,row.id)
    if not isinstance(reason,str) or not reason.strip():raise IngestionError('catalog_reason_required')
    return undo_change(change.id,actor=actor,reason=reason,idempotency_key=idempotency_key)

