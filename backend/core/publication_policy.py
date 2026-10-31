"""Publication-use guards; candidate storage/reading is deliberately separate.

These checks inspect current database facts. They do not approve an OCR result,
verify a signature or replace the later transactional publication service.
"""
import uuid

from django.core.exceptions import ValidationError

from .validation import canonical_digest, locator_contract


def fresh_actor(actor):
    from django.contrib.auth import get_user_model
    if not actor or not getattr(actor, 'pk', None):
        return None
    return get_user_model().objects.filter(pk=actor.pk, is_active=True).first()


def evidence_use_blockers(proof_id, contract_id, actor, *, prefix, suffix='', source_prefix=None):
    """Every used source needs exactly one current confirmed exact-version link.

    Legacy SourceOccurrence.cluster is neither a fallback nor an override. A
    parser proof additionally needs its intact, complete extraction snapshot.
    Unchecked local OCR remains auxiliary even if its state is mislabeled.
    """
    from .models import Evidence, DocumentLinkRevision, ExtractionSnapshot, can_view_evidence
    from backend.ingestion.parsers import REJECTED_VERSIONS

    errors = []
    source_prefix = source_prefix or prefix + '_source'

    def issue(code):
        errors.append(prefix + '_' + code + suffix)

    try:
        proof = Evidence.objects.select_related('occurrence__asset').get(pk=uuid.UUID(str(proof_id)))
    except (ValueError, TypeError, AttributeError, Evidence.DoesNotExist):
        issue('invalid')
        return errors

    heads = list(DocumentLinkRevision.objects.filter(
        occurrence_id=proof.occurrence_id, next_revision__isnull=True).order_by('id')[:2])
    if not heads:
        errors.append(source_prefix + '_link_required' + suffix)
    elif len(heads) != 1:
        errors.append(source_prefix + '_link_ambiguous' + suffix)
    elif heads[0].state != 'confirmed':
        errors.append(source_prefix + '_link_unconfirmed' + suffix)
    elif heads[0].contract_id != contract_id:
        issue('wrong_contract_version')

    try:
        locator_contract(proof.locator)
        if proof.locator['kind'] == 'file':
            issue('needs_specific_locator')
    except (ValidationError, KeyError, TypeError):
        issue('needs_specific_locator')

    observation = proof.raw_observation
    if observation.get('extraction_state') != 'parsed':
        issue('incomplete_extraction')
    if proof.extraction_method == 'local_ocr_candidate':
        issue('unreviewed_ocr')
    if proof.extraction_version in REJECTED_VERSIONS:
        issue('parser_release_rejected')
    if proof.extraction_method == 'source_preserving_parser':
        try:
            extraction = ExtractionSnapshot.objects.get(pk=uuid.UUID(str(observation.get('extraction_id'))))
            intact = (extraction.occurrence_id == proof.occurrence_id
                      and extraction.input_sha256 == proof.occurrence.asset.sha256
                      and extraction.parser_version == proof.extraction_version
                      and extraction.state == extraction.payload.get('state') == 'parsed'
                      and canonical_digest(extraction.payload) == extraction.payload_sha256
                      and observation.get('payload_sha256') == extraction.payload_sha256)
        except (ValueError, TypeError, AttributeError, ExtractionSnapshot.DoesNotExist):
            intact = False
        if not intact:
            issue('extraction_snapshot_invalid')

    asset = proof.occurrence.asset
    if not asset.storage_key or asset.verified_sha256 != asset.sha256:
        issue('controlled_source_not_verified')
    if not can_view_evidence(actor, proof):
        issue('permission')
    return errors
