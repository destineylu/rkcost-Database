"""Catalog confirmation is separate from contract authority and price publication."""
from django.contrib.auth import get_user_model


def fresh_actor(actor):
    if not actor or not getattr(actor,'pk',None):return None
    return get_user_model().objects.filter(pk=actor.pk,is_active=True).first()


def required_occurrences(occurrence,contract,cluster,evidence_ids,*,authority=None):
    from backend.core.models import Evidence,ContractVersion
    ids={occurrence.pk}
    if authority is None:
        ids.update(Evidence.objects.filter(pk__in=evidence_ids).values_list('occurrence_id',flat=True))
    else:
        ids.update(authority.proofs[str(key)].occurrence_id for key in evidence_ids if str(key) in authority.proofs)
    if contract and contract.primary_evidence_id:ids.add(contract.primary_evidence.occurrence_id)
    elif cluster:
        if authority is None:
            ids.update(ContractVersion.objects.filter(cluster=cluster,primary_evidence__isnull=False).values_list('primary_evidence__occurrence_id',flat=True))
        else:ids.update(authority.cluster_sources[cluster.id])
    return ids


def has_review_grants(actor,occurrence_ids):
    from backend.core.models import SourceGrant
    if not actor:return False
    granted=set(SourceGrant.objects.filter(user=actor,user__is_active=True,revoked_at__isnull=True,can_review=True,
        occurrence_id__in=occurrence_ids).values_list('occurrence_id',flat=True))
    return set(occurrence_ids)<=granted


def confirmation_errors(*,actor,occurrence,contract,cluster,reasoning,evidence_ids,attachment=False):
    from backend.core.models import Evidence,DocumentLinkRevision
    actor=fresh_actor(actor);errors=[]
    if not actor or not (attachment or actor.has_perm('core.confirm_catalog_link')):errors.append('catalog_confirm_permission_required')
    if not contract or not cluster:errors.append('catalog_exact_contract_required')
    if not attachment and not has_review_grants(actor,required_occurrences(occurrence,contract,cluster,evidence_ids)):
        errors.append('catalog_review_grants_required')
    proofs={str(p.id):p for p in Evidence.objects.filter(pk__in=evidence_ids)}
    if not any(p.occurrence_id==occurrence.pk and p.locator['kind']!='file' for p in proofs.values()):
        errors.append('catalog_specific_source_proof_required')
    blockers=reasoning.get('blockers',[])
    if not isinstance(blockers,list) or any(not isinstance(issue,str) or not issue for issue in blockers):
        errors.append('catalog_blockers_invalid');return errors
    previous=DocumentLinkRevision.objects.filter(occurrence=occurrence,next_revision__isnull=True).first()
    previous_blockers=previous.reasoning.get('blockers',[]) if previous else []
    if any(issue not in blockers for issue in previous_blockers):errors.append('catalog_existing_blockers_required')
    resolutions=reasoning.get('resolutions',{})
    if not isinstance(resolutions,dict):errors.append('catalog_resolutions_invalid');return errors
    for issue in blockers:
        resolution=resolutions.get(issue)
        if not isinstance(resolution,dict) or not isinstance(resolution.get('reason'),str) or not resolution['reason'].strip():
            errors.append('catalog_unresolved:'+issue);continue
        proof=proofs.get(resolution.get('evidence_id'))
        if not proof or proof.locator['kind']=='file':errors.append('catalog_resolution_proof_required:'+issue)
    return errors
