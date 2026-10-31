"""Batch receipts and source occurrences, with per-item transaction isolation.

File storage and DB are not one distributed transaction: a rollback may leave a
verified unreferenced blob. Retry reuses it; this module never deletes originals.
"""
import uuid
import re
from django.core.exceptions import ValidationError
from django.db import transaction
from backend.core.models import (AuditEvent, Evidence, ImportBatch, ImportItem,
                                 SourceAsset, SourceOccurrence)
from backend.core.validation import canonical_digest
from .storage import IngestionError


def _register(source_root, storage, namespace, record):
    key, extension = storage.ingest(source_root, record)
    with transaction.atomic():
        asset, created = SourceAsset.objects.get_or_create(sha256=record['sha256'], defaults={
            'size_bytes': record['bytes'], 'extension': extension, 'storage_key': key,
            'verified_sha256': record['sha256']})
        if (asset.size_bytes, asset.extension) != (record['bytes'], extension):
            raise IngestionError('asset_identity_conflict')
        if not created:
            if asset.storage_key not in [None, key]:
                raise IngestionError('asset_storage_conflict')
            asset.storage_key, asset.verified_sha256 = key, record['sha256']
            asset.save()
        occurrence, _ = SourceOccurrence.objects.get_or_create(
            registry_namespace=namespace, registry_id=record['id'], defaults={
                'asset': asset, 'original_path': record['path']})
        if occurrence.asset_id != asset.id or occurrence.original_path != record['path']:
            raise IngestionError('occurrence_identity_conflict')
        evidence, _ = Evidence.objects.get_or_create(occurrence=occurrence, key='whole-original',
            extraction_version='T06-registration-v1', defaults={
                'locator_raw': '整份原件；尚未解析页码/单元格', 'locator': {'kind': 'file'},
                'extraction_method': 'registration_only', 'raw_observation': {'format_signature': extension}})
        return evidence


def import_batch(*, records, namespace, idempotency_key, actor, source_root, storage):
    if not actor or not actor.is_active or not actor.has_perm('core.add_sourceasset'):
        raise IngestionError('import_permission_required')
    if not isinstance(namespace, str) or not namespace or len(namespace) > 80 or not records:
        raise IngestionError('invalid_request')
    try:
        entries = [{key: record[key] for key in ['id', 'path', 'sha256', 'bytes', 'extension']} for record in records]
        batch_key = uuid.UUID(str(idempotency_key))
        for record in entries:
            if (not isinstance(record['id'], str) or not 0 < len(record['id']) <= 160 or
                not isinstance(record['path'], str) or not record['path'] or
                not isinstance(record['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', record['sha256']) or
                not isinstance(record['extension'], str) or not 0 < len(record['extension']) <= 20 or
                type(record['bytes']) is not int):
                raise IngestionError('invalid_request')
    except (KeyError, TypeError, ValueError):
        raise IngestionError('invalid_request') from None
    if len({r['id'] for r in entries}) != len(entries):
        raise IngestionError('duplicate_registry_id_in_batch')
    request = {'records': entries}
    request_hash = canonical_digest({'namespace': namespace, **request})
    batch, _ = ImportBatch.objects.get_or_create(idempotency_key=batch_key, defaults={
        'request_sha256': request_hash, 'namespace': namespace, 'actor': actor, 'request': request})
    if batch.request_sha256 != request_hash or batch.actor_id != actor.id:
        raise IngestionError('idempotency_conflict')
    # Synchronous CLI only. A DB row lock guards the complete per-item DB result.
    # Same batch replay returns its frozen receipt; it is not a fresh source audit.
    with transaction.atomic():
        batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
        if batch.state != 'running':
            return batch
        for position, record in enumerate(entries, 1):
            if ImportItem.objects.filter(batch=batch, position=position).exists():
                continue
            try:
                # Savepoint covers asset, occurrence, evidence and result together.
                with transaction.atomic():
                    evidence = _register(source_root, storage, namespace, record)
                    ImportItem.objects.create(batch=batch, position=position, registry_id=record['id'],
                        original_path=record['path'], expected_sha256=record['sha256'],
                        state='registered', evidence=evidence)
            except IngestionError as exc:
                code = exc.code
            except ValidationError:
                code = 'invalid_record'
            except OSError:
                code = 'filesystem_error'
            else:
                continue
            ImportItem.objects.create(batch=batch, position=position, registry_id=record['id'],
                original_path=record['path'], expected_sha256=record['sha256'], state='failed', error_code=code)
        failed = ImportItem.objects.filter(batch=batch, state='failed').count()
        batch.state = 'complete' if not failed else 'failed' if failed == len(entries) else 'partial'
        batch.save()
        AuditEvent.objects.create(actor=actor, operation='source.import', entity_type='ImportBatch',
            entity_id=batch.id, idempotency_key=batch.idempotency_key,
            payload={'state': batch.state, 'registered': len(entries) - failed, 'failed': failed})
    return batch


def receipt(batch):
    return {'batch_id': str(batch.id), 'state': batch.state, 'idempotency_key': str(batch.idempotency_key),
        'request_sha256': batch.request_sha256, 'items': [{
            'registry_id': item.registry_id, 'original_path': item.original_path,
            'sha256': item.expected_sha256, 'state': item.state, 'error_code': item.error_code,
            'evidence_id': str(item.evidence_id) if item.evidence_id else None,
            'storage_key': item.evidence.occurrence.asset.storage_key if item.evidence_id else None,
        } for item in ImportItem.objects.filter(batch=batch).select_related('evidence__occurrence__asset').order_by('position')]}
