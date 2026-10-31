"""Evidence UUID -> authorized occurrence -> verified controlled stream.

Service contract only; HTTP/session workbench integration is a later task.
"""
import uuid
from backend.core.models import Evidence, can_view_evidence
from .storage import IngestionError


def open_evidence(evidence_id, *, user, storage, authority=None):
    # Same error for absence, malformed UUID, disabled user and denied grant.
    try:
        key=str(uuid.UUID(str(evidence_id)))
        if authority is not None:
            evidence=authority.proofs.get(key)
            if evidence is None:raise Evidence.DoesNotExist
        else:evidence = Evidence.objects.select_related('occurrence__asset').get(pk=key)
    except (ValueError, TypeError, AttributeError, Evidence.DoesNotExist):
        raise IngestionError('evidence_unavailable') from None
    if not (authority.can_view(evidence) if authority is not None and user.pk==authority.actor.pk else can_view_evidence(user,evidence)):
        raise IngestionError('evidence_unavailable')
    asset = evidence.occurrence.asset
    if asset.verified_sha256 != asset.sha256:
        raise IngestionError('controlled_copy_not_verified')
    if authority is not None:return authority.open_verified(asset,storage)
    return storage.open_verified(asset.storage_key, asset.sha256, asset.size_bytes)
