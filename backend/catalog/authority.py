"""Evidence-backed authority revisions, explicit bindings and atomic audit receipts."""
import uuid
from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError, OperationalError
from django.db.models import F

from backend.core.models import (CaseCluster,ContractVersion,Evidence,ExtractionSnapshot,
    SourceOccurrence,SourceGrant,AuditEvent,can_view_evidence)
from backend.core.validation import canonical_digest, locator_contract
from backend.ingestion.access import open_evidence
from backend.ingestion.storage import IngestionError
from backend.ingestion.parsers import REJECTED_VERSIONS
from .policy import fresh_actor,has_review_grants,required_occurrences
from .linking import current_link,change_links
from .authority_schema import (SCHEMA,identifier,normalize_request,confirmation_blockers,snapshot_contract)


def proof_manifest(proof):
    return {'evidence_id':str(proof.id),'occurrence_id':str(proof.occurrence_id),
        'source_sha256':proof.occurrence.asset.sha256,'locator':proof.locator,
        'extraction_method':proof.extraction_method,'extraction_version':proof.extraction_version,
        'raw_observation':proof.raw_observation,'raw_text_sha256':canonical_digest(proof.raw_text)}


def checked_version(version):
    if version.snapshot.get('schema')==SCHEMA:
        try:snapshot_contract(version)
        except (ValidationError,ValueError,TypeError,KeyError):
            raise IngestionError('authority_snapshot_corrupt') from None
    return version


def version_sources(version):
    ids=set()
    if version.primary_evidence_id:ids.add(version.primary_evidence.occurrence_id)
    if version.snapshot.get('schema')==SCHEMA:
        checked_version(version)
        ids.update(uuid.UUID(s['occurrence_id']) for s in version.snapshot['content']['request']['sources'])
    return ids


def readable(actor,version):
    actor=fresh_actor(actor);required=version_sources(version)
    return bool(actor and required and required<=set(SourceGrant.objects.filter(
        user=actor,revoked_at__isnull=True).values_list('occurrence_id',flat=True)))


def history(actor,cluster_id):
    try:cluster_id=identifier(cluster_id)
    except ValidationError:raise IngestionError('authority_unavailable') from None
    return [checked_version(v) for v in ContractVersion.objects.filter(cluster_id=cluster_id).select_related(
        'primary_evidence__occurrence__asset').order_by('-version') if readable(actor,v)]


def _proof(proof,actor,storage,complete,*,authority=None):
    if not (authority.can_view(proof) if authority is not None else can_view_evidence(actor,proof)):raise IngestionError('authority_unavailable')
    try:locator_contract(proof.locator)
    except ValidationError:raise IngestionError('authority_specific_proof_required') from None
    if proof.locator['kind']=='file':raise IngestionError('authority_specific_proof_required')
    if proof.extraction_version in REJECTED_VERSIONS:raise IngestionError('authority_parser_rejected')
    if proof.extraction_method=='local_ocr_candidate' and complete:
        raise IngestionError('authority_unreviewed_ocr')
    if complete and proof.raw_observation.get('extraction_state')!='parsed':
        raise IngestionError('authority_incomplete_extraction')
    if proof.extraction_method=='source_preserving_parser':
        try:
            identity=identifier(proof.raw_observation.get('extraction_id'))
            snap=authority.extraction(identity) if authority is not None else ExtractionSnapshot.objects.get(pk=identity)
            valid=(snap.occurrence_id==proof.occurrence_id and snap.input_sha256==proof.occurrence.asset.sha256
                and snap.parser_version==proof.extraction_version and snap.state==snap.payload.get('state')
                and (authority.payload_digest(snap) if authority is not None else canonical_digest(snap.payload))==snap.payload_sha256
                and proof.raw_observation.get('payload_sha256')==snap.payload_sha256
                and (snap.state=='parsed' if complete else snap.state in ['parsed','partial']))
        except (ValidationError,ExtractionSnapshot.DoesNotExist,TypeError,ValueError):valid=False
        if not valid:raise IngestionError('authority_extraction_snapshot_invalid')
    with open_evidence(proof.id,user=actor,storage=storage,**({'authority':authority} if authority is not None else {})):pass


def save_authority(*,actor,cluster_id,payload,storage):
    """Only candidates write without confirmation; identity never implies applicability."""
    try:
        cluster_id=identifier(cluster_id);request,key=normalize_request(payload)
        digest=canonical_digest(request)
    except (ValidationError,TypeError,ValueError):raise IngestionError('authority_invalid_request') from None
    permission='core.propose_contract_authority' if request['operation']=='candidate' else 'core.confirm_contract_authority'
    actor=fresh_actor(actor)
    if not actor or not actor.has_perm(permission):raise IngestionError('authority_unavailable')
    audit_key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-B3.2:'+str(actor.pk)+':'+key)
    try:
        with transaction.atomic():
            cluster=CaseCluster.objects.select_for_update().filter(pk=cluster_id).first()
            if not cluster:raise IngestionError('authority_unavailable')
            CaseCluster.objects.filter(pk=cluster.pk).update(name=F('name')) # SQLite writer lock; no fact change.
            actor=fresh_actor(actor)
            if not actor or not actor.has_perm(permission):raise IngestionError('authority_unavailable')
            previous=ContractVersion.objects.select_related('primary_evidence__occurrence__asset').filter(
                pk=request['expected_version_id'],cluster=cluster).first()
            if not previous or not readable(actor,previous):raise IngestionError('authority_unavailable')
            checked_version(previous)
            source_ids=[s['occurrence_id'] for s in request['sources']]
            sources=list(SourceOccurrence.objects.select_for_update().filter(pk__in=source_ids).order_by('id'))
            if len(sources)!=len(source_ids):raise IngestionError('authority_unavailable')
            proof_ids=[v for s in request['sources'] for v in s['evidence_ids']]
            proofs={str(p.id):p for p in Evidence.objects.filter(pk__in=proof_ids).select_related('occurrence__asset')}
            if len(proofs)!=len(proof_ids):raise IngestionError('authority_unavailable')
            required=version_sources(previous)|{s.id for s in sources}
            source_contexts=[];heads={}
            for source in request['sources']:
                from backend.core.models import DocumentLinkRevision
                if DocumentLinkRevision.objects.filter(occurrence_id=source['occurrence_id'],next_revision__isnull=True).count()>1:
                    raise IngestionError('authority_ambiguous_association')
                head=current_link(source['occurrence_id']);heads[source['occurrence_id']]=head
                # Current and expected old contexts both need grants, even on replay.
                old=DocumentLinkRevision.objects.select_related('contract__primary_evidence','cluster').filter(
                    pk=source['expected_revision_id'],occurrence_id=source['occurrence_id']).first() if source['expected_revision_id'] else None
                if source['expected_revision_id'] and not old:raise IngestionError('authority_unavailable')
                for context in [old,head]:
                    if context:required|=required_occurrences(context.occurrence,context.contract,context.cluster,context.evidence_ids)
                for proof_id in source['evidence_ids']:
                    proof=proofs[proof_id]
                    if str(proof.occurrence_id)!=source['occurrence_id']:raise IngestionError('authority_unavailable')
                    _proof(proof,actor,storage,request['operation']!='candidate')
                    if canonical_digest(proof_manifest(proof))!=source['evidence_sha256'][proof_id]:
                        raise IngestionError('authority_proof_changed')
                source_contexts.append({'occurrence_id':source['occurrence_id'],
                    'proofs':[proof_manifest(proofs[p]) for p in source['evidence_ids']]})
            if not has_review_grants(actor,required):raise IngestionError('authority_unavailable')
            primary_source=next(s for s in request['sources'] if request['primary_evidence_id'] in s['evidence_ids'])
            if primary_source['relation_kind']!='contract_text':raise IngestionError('authority_primary_contract_text_required')
            if request['operation']!='candidate':
                for field in ['identity','execution_basis']:
                    pointer=request['observations'][field]['evidence_id']
                    if pointer is not None and not any(pointer in s['evidence_ids'] and s['relation_kind']=='contract_text' for s in request['sources']):
                        raise IngestionError('authority_identity_contract_text_required:'+field)
            prior=AuditEvent.objects.filter(idempotency_key=audit_key).first()
            if prior:
                if prior.actor_id!=actor.pk or prior.operation!='contract.authority.'+request['operation'] or prior.payload.get('request_sha256')!=digest:
                    raise IngestionError('authority_idempotency_conflict')
                version=ContractVersion.objects.select_related('primary_evidence__occurrence__asset').filter(pk=prior.entity_id).first()
                if not version or prior.entity_type!='ContractVersion' or version.snapshot.get('schema')!=SCHEMA:
                    raise IngestionError('authority_snapshot_corrupt')
                checked_version(version)
                if version.snapshot['sha256']!=prior.payload.get('snapshot_sha256') or version.snapshot['content']['request']!=request or version.snapshot['content']['actor_id']!=str(prior.actor_id) or not readable(actor,version):
                    raise IngestionError('authority_snapshot_corrupt')
                return version
            latest=ContractVersion.objects.filter(cluster=cluster).order_by('-version').first()
            if latest.id!=previous.id:raise IngestionError('authority_stale_version')
            for source in request['sources']:
                head=heads[source['occurrence_id']]
                if (str(head.id) if head else None)!=source['expected_revision_id']:
                    raise IngestionError('authority_stale_association')
            previous_issues=previous.snapshot['content']['remaining_issues'] if previous.snapshot.get('schema')==SCHEMA else previous.snapshot.get('blockers',[])
            if not isinstance(previous_issues,list) or any(not isinstance(i,str) for i in previous_issues):
                raise IngestionError('authority_previous_issues_invalid')
            blockers=confirmation_blockers(request,previous_issues)
            if blockers:raise IngestionError(blockers[0])
            issue_set=set(request['unresolved'])|set(previous_issues)
            issues=sorted(issue_set if request['operation']=='candidate' else issue_set-set(request['resolutions']))
            applicable=request['operation']=='applicability';observations=request['observations']
            version=ContractVersion(cluster=cluster,version=previous.version+1,supersedes=previous,
                name=observations['identity']['value'] or previous.name,business_number=observations['business_number']['value'],
                primary_evidence=proofs[request['primary_evidence_id']],
                authority_state='candidate' if request['operation']=='candidate' else 'confirmed',
                applicability_confirmed=applicable,pricing_mode=observations['pricing_mode']['value'] if applicable else 'not_confirmed',
                validity_from=date.fromisoformat(observations['validity_from']['value']) if applicable else None,
                validity_to=date.fromisoformat(observations['validity_to']['value']) if applicable else None)
            content={'contract_id':str(version.id),'cluster_id':cluster_id,'version':version.version,
                'supersedes_id':str(previous.id),'actor_id':str(actor.pk),'request':request,'request_sha256':digest,
                'sources':source_contexts,'remaining_issues':issues,'price_approved':False}
            version.snapshot={'schema':SCHEMA,'content':content,'sha256':canonical_digest(content)}
            version.save()
            change=None
            if request['operation']!='candidate':
                entries=[]
                for source in request['sources']:
                    head=heads[source['occurrence_id']]
                    link_issues=head.reasoning.get('blockers',[]) if head else []
                    entries.append({'occurrence_id':source['occurrence_id'],'expected_revision_id':source['expected_revision_id'],
                        'cluster_id':cluster_id,'contract_id':str(version.id),'relation_kind':source['relation_kind'],'state':'confirmed',
                        'evidence_ids':source['evidence_ids'],'reasoning':{'blockers':link_issues,'resolutions':source['resolutions'],
                            'authority_transaction_version_id':str(version.id),'price_approved':False}})
                change=change_links(entries=entries,actor=actor,operation='confirm',reason=request['reason'],
                    idempotency_key=uuid.uuid5(audit_key,'exact-source-bindings'))
            AuditEvent.objects.create(actor=actor,operation='contract.authority.'+request['operation'],entity_type='ContractVersion',
                entity_id=version.id,idempotency_key=audit_key,expected_version=previous.version,
                payload={'request_sha256':digest,'snapshot_sha256':version.snapshot['sha256'],
                    'catalog_change_id':str(change.id) if change else None,'price_approved':False})
            return version
    except IntegrityError:raise IngestionError('authority_stale_version') from None
    except OperationalError:raise IngestionError('authority_busy') from None
    except ValidationError:raise IngestionError('authority_invalid_request') from None
