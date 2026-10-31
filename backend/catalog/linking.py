"""Private proposal import and human association changes; no price/authority updates.

Row locks serialize changes by occurrence in PostgreSQL; SQLite pilot execution is
not evidence of PostgreSQL concurrency correctness. Transactions include the whole
multi-document change, revision history and audit receipt.
"""
import copy
import uuid
from django.core.exceptions import ValidationError
from django.db import transaction
from backend.core.models import (CatalogChange,DocumentLinkRevision,SourceOccurrence,CaseCluster,
    ContractVersion,Evidence,AuditEvent,SourceGrant)
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from .policy import fresh_actor,required_occurrences,has_review_grants,confirmation_errors

VERSION='T09-linking-v1'
ENTRY_KEYS={'occurrence_id','expected_revision_id','cluster_id','contract_id','relation_kind','state','reasoning','evidence_ids'}


def current_link(occurrence_id):
    return DocumentLinkRevision.objects.filter(occurrence_id=occurrence_id,next_revision__isnull=True).select_related(
        'change','contract__primary_evidence','cluster').first()


def _uuid(value,nullable=False):
    if nullable and value is None:return None
    try:return uuid.UUID(str(value))
    except (ValueError,TypeError,AttributeError):raise IngestionError('catalog_invalid_request') from None


def _prepare(entries):
    if not isinstance(entries,list) or not 0<len(entries)<=100:raise IngestionError('catalog_invalid_request')
    result=[];seen=set()
    for item in entries:
        if not isinstance(item,dict) or set(item)!=ENTRY_KEYS:raise IngestionError('catalog_invalid_request')
        item=copy.deepcopy(item)
        for key in ['occurrence_id','expected_revision_id','cluster_id','contract_id']:
            value=_uuid(item[key],key!='occurrence_id');item[key]=str(value) if value else None
        if item['occurrence_id'] in seen:raise IngestionError('catalog_duplicate_occurrence')
        seen.add(item['occurrence_id'])
        if not isinstance(item['reasoning'],dict) or not isinstance(item['evidence_ids'],list) or not item['evidence_ids']:
            raise IngestionError('catalog_invalid_request')
        item['evidence_ids']=[str(_uuid(v)) for v in item['evidence_ids']]
        if len(item['evidence_ids'])>200 or len(set(item['evidence_ids']))!=len(item['evidence_ids']):raise IngestionError('catalog_invalid_request')
        if not isinstance(item['state'],str) or not isinstance(item['relation_kind'],str) or item['state'] not in ['candidate','conflicted','confirmed','unknown','retracted'] or item['relation_kind'] not in dict(DocumentLinkRevision._meta.get_field('relation_kind').choices):
            raise IngestionError('catalog_invalid_request')
        result.append(item)
    return sorted(result,key=lambda item:item['occurrence_id'])


def _context(item,occurrence):
    cluster=CaseCluster.objects.filter(pk=item['cluster_id']).first() if item['cluster_id'] else None
    contract=ContractVersion.objects.select_related('primary_evidence','cluster').filter(pk=item['contract_id']).first() if item['contract_id'] else None
    if (item['cluster_id'] and not cluster) or (item['contract_id'] and not contract):raise IngestionError('catalog_unavailable')
    if contract and (not cluster or contract.cluster_id!=cluster.id):raise IngestionError('catalog_unavailable')
    proofs=list(Evidence.objects.filter(pk__in=item['evidence_ids']).select_related('occurrence'))
    if len(proofs)!=len(item['evidence_ids']):raise IngestionError('catalog_unavailable')
    allowed={occurrence.pk}
    if cluster:allowed.update(ContractVersion.objects.filter(cluster=cluster,primary_evidence__isnull=False).values_list('primary_evidence__occurrence_id',flat=True))
    if not any(p.occurrence_id==occurrence.pk for p in proofs) or any(p.occurrence_id not in allowed for p in proofs):
        raise IngestionError('catalog_unavailable')
    previous=DocumentLinkRevision.objects.select_related('contract__primary_evidence','cluster').filter(pk=item['expected_revision_id']).first() if item['expected_revision_id'] else None
    if item['expected_revision_id'] and (not previous or previous.occurrence_id!=occurrence.pk):raise IngestionError('catalog_unavailable')
    required=required_occurrences(occurrence,contract,cluster,item['evidence_ids'])
    if previous:required|=required_occurrences(occurrence,previous.contract,previous.cluster,previous.evidence_ids)
    return cluster,contract,required


def _apply(*,entries,actor,operation,reason,idempotency_key,reverts=None,attachment=False):
    actor=fresh_actor(actor)
    if not actor or not (attachment or actor.has_perm('core.add_catalogchange')):raise IngestionError('catalog_unavailable')
    if not isinstance(reason,str) or not reason.strip() or len(reason)>5000:raise IngestionError('catalog_invalid_request')
    entries=_prepare(entries);key=_uuid(idempotency_key)
    request={'version':VERSION,'operation':operation,'reason':reason,'reverts':str(reverts.pk) if reverts else None,'entries':entries}
    try: digest=canonical_digest(request)
    except (ValueError,TypeError):raise IngestionError('catalog_invalid_request') from None
    with transaction.atomic():
        sources=list(SourceOccurrence.objects.select_for_update().filter(pk__in=[e['occurrence_id'] for e in entries]).order_by('id'))
        if len(sources)!=len(entries):raise IngestionError('catalog_unavailable')
        byid={str(o.id):o for o in sources};contexts={}
        for item in entries:
            occurrence=byid[item['occurrence_id']];context=_context(item,occurrence);contexts[item['occurrence_id']]=context
            if operation!='propose' and not attachment and not has_review_grants(actor,context[2]):raise IngestionError('catalog_unavailable')
            if item['state']=='confirmed':
                errors=confirmation_errors(actor=actor,occurrence=occurrence,contract=context[1],cluster=context[0],reasoning=item['reasoning'],evidence_ids=item['evidence_ids'],attachment=attachment)
                if errors:raise IngestionError(errors[0])
            if operation=='propose' and item['state'] in ['confirmed','retracted']:
                raise IngestionError('catalog_proposal_cannot_confirm_or_retract')
        prior=CatalogChange.objects.filter(idempotency_key=key).first()
        if prior:
            if prior.actor_id!=actor.pk or prior.request_sha256!=digest or canonical_digest(prior.request)!=prior.request_sha256:
                raise IngestionError('catalog_idempotency_conflict')
            return prior
        if reverts and CatalogChange.objects.filter(reverts=reverts).exists():raise IngestionError('catalog_change_already_undone')
        for item in entries:
            current=current_link(item['occurrence_id'])
            if (str(current.id) if current else None)!=item['expected_revision_id']:raise IngestionError('catalog_stale_revision')
            if operation=='propose' and current and (current.change.operation!='propose' or current.state=='confirmed'):
                raise IngestionError('catalog_manual_revision_preserved')
        change=CatalogChange.objects.create(idempotency_key=key,request_sha256=digest,actor=actor,operation=operation,reason=reason,request=request,reverts=reverts)
        for item in entries:
            occurrence=byid[item['occurrence_id']];previous=current_link(occurrence.pk);cluster,contract,_=contexts[item['occurrence_id']]
            DocumentLinkRevision.objects.create(occurrence=occurrence,change=change,revision=previous.revision+1 if previous else 1,
                supersedes=previous,cluster=cluster,contract=contract,relation_kind=item['relation_kind'],state=item['state'],
                reasoning=item['reasoning'],evidence_ids=item['evidence_ids'])
        AuditEvent.objects.create(actor=actor,operation='catalog.'+operation,entity_type='CatalogChange',entity_id=change.id,
            idempotency_key=change.idempotency_key,payload={'request_sha256':digest,'documents':len(entries),'price_or_contract_authority_changed':False,**({'automatic_attachment':True} if attachment else {})})
        return change


def propose_links(*,entries,actor,reason,idempotency_key):
    """Private collector permission; never expose this as a public grant bypass."""
    return _apply(entries=entries,actor=actor,operation='propose',reason=reason,idempotency_key=idempotency_key)


def link_work_attachment(*,occurrence,contract,evidence_ids,actor,work_key,idempotency_key):
    """Internal step of saving a repair report: ties its own new attachment to its agreement.

    Not a grant bypass: the caller has checked the reporter's access, and only a source that has never been linked qualifies.
    """
    if current_link(occurrence.pk):raise IngestionError('catalog_manual_revision_preserved')
    reason=f'系统自动登记维修提报附件：工单{work_key}，提报人{actor.get_username()}'
    entries=[{'occurrence_id':str(occurrence.pk),'expected_revision_id':None,'cluster_id':str(contract.cluster_id),'contract_id':str(contract.pk),
        'relation_kind':'boq_detail','state':'confirmed','evidence_ids':[str(e) for e in evidence_ids],
        'reasoning':{'blockers':[],'resolutions':{},'business_reason':reason,'automatic_attachment':True,'work_key':work_key,'reporter':actor.get_username()}}]
    return _apply(entries=entries,actor=actor,operation='confirm',reason=reason,idempotency_key=idempotency_key,attachment=True)


def change_links(*,entries,actor,operation,reason,idempotency_key):
    if operation not in ['relink','merge','split','retract','confirm']:raise IngestionError('catalog_invalid_operation')
    entries=_prepare(entries)
    if operation=='merge' and (len(entries)<2 or len({(e.get('cluster_id'),e.get('contract_id')) for e in entries})!=1):
        raise IngestionError('catalog_merge_requires_one_target')
    if operation=='split' and (len(entries)<2 or len({(e.get('cluster_id'),e.get('contract_id')) for e in entries})<2):
        raise IngestionError('catalog_split_requires_distinct_targets')
    if operation=='confirm' and any(e.get('state')!='confirmed' for e in entries):raise IngestionError('catalog_confirm_state_required')
    if operation=='retract' and any(e.get('state')!='retracted' for e in entries):raise IngestionError('catalog_retract_state_required')
    return _apply(entries=entries,actor=actor,operation=operation,reason=reason,idempotency_key=idempotency_key)


def undo_change(change_id,*,actor,reason,idempotency_key):
    try:change=CatalogChange.objects.get(pk=_uuid(change_id))
    except CatalogChange.DoesNotExist:raise IngestionError('catalog_unavailable') from None
    entries=[]
    for revision in change.revisions.select_related('supersedes').all():
        before=revision.supersedes
        entries.append({'occurrence_id':str(revision.occurrence_id),'expected_revision_id':str(revision.id),
            'cluster_id':str(before.cluster_id) if before and before.cluster_id else None,
            'contract_id':str(before.contract_id) if before and before.contract_id else None,
            'relation_kind':before.relation_kind if before else 'unclassified','state':before.state if before else 'retracted',
            'reasoning':{**(before.reasoning if before else {}),'undo_of':str(change.id)},
            'evidence_ids':before.evidence_ids if before else [str(p.id) for p in Evidence.objects.filter(
                pk__in=revision.evidence_ids,occurrence_id=revision.occurrence_id).order_by('id')]})
    return _apply(entries=entries,actor=actor,operation='undo',reason=reason,idempotency_key=idempotency_key,reverts=change)


def visible_catalog(user):
    """All current rows and target/proof metadata must fit the viewer's grants."""
    user=fresh_actor(user)
    if not user:return []
    grants=set(SourceGrant.objects.filter(user=user,user__is_active=True,revoked_at__isnull=True).values_list('occurrence_id',flat=True))
    result=[]
    for row in DocumentLinkRevision.objects.filter(next_revision__isnull=True,occurrence_id__in=grants).select_related('occurrence','contract__primary_evidence','cluster'):
        if not required_occurrences(row.occurrence,row.contract,row.cluster,row.evidence_ids)<=grants:continue
        result.append({'revision_id':str(row.id),'source_id':row.occurrence.registry_id,'state':row.state,
            'cluster_id':str(row.cluster_id) if row.cluster_id else None,'contract_id':str(row.contract_id) if row.contract_id else None,
            'relation_kind':row.relation_kind,'reasoning':row.reasoning,'evidence_ids':row.evidence_ids})
    return result
