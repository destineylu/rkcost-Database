import hashlib
import io
import tempfile
import uuid
import zipfile
from pathlib import Path
from django.contrib.auth.models import AnonymousUser, Permission, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone
from backend.core.models import (AuditEvent, Evidence, ImportBatch, ImportItem,
    SourceAsset, SourceGrant, SourceOccurrence)
from backend.ingestion.access import open_evidence
from backend.ingestion.registry import import_batch, receipt
from backend.ingestion.storage import IngestionError, LocalStorage, beneath, safe_relative


def pdf(text='test'):
    # Signature fixture only; not a page parser or real business evidence.
    return f'%PDF-1.4\n{text}\n%%EOF\n'.encode()


def zipped(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return stream.getvalue()


class RegistryTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'originals'; self.source.mkdir()
        self.storage = LocalStorage(self.root / 'controlled')
        self.actor = User.objects.create_user(username='fixture-importer')
        self.actor.user_permissions.add(Permission.objects.get(codename='add_sourceasset', content_type__app_label='core'))
        self.reader = User.objects.create_user(username='fixture-reader')

    def record(self, name='资料/合同 空格.pdf', content=None, rid='F1', ext='.pdf'):
        content = pdf() if content is None else content
        path = self.source / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(content)
        return {'id': rid, 'path': name, 'sha256': hashlib.sha256(content).hexdigest(), 'bytes': len(content), 'extension': ext}

    def run_batch(self, records, key=None, actor=None):
        return import_batch(records=records, namespace='fixture', idempotency_key=key or uuid.uuid4(),
            actor=actor or self.actor, source_root=self.source, storage=self.storage)

    def error(self, code, callback):
        with self.assertRaises(IngestionError) as caught:
            callback()
        self.assertEqual(caught.exception.code, code)

    def test_replay_and_new_batch_are_idempotent(self):
        record = self.record(); key = uuid.uuid4()
        first = receipt(self.run_batch([record], key))
        self.assertEqual(receipt(self.run_batch([record], key)), first)
        self.run_batch([record])
        self.assertEqual((SourceAsset.objects.count(), SourceOccurrence.objects.count(), Evidence.objects.count()), (1, 1, 1))
        self.assertEqual((ImportBatch.objects.count(), ImportItem.objects.count(), AuditEvent.objects.count()), (2, 2, 2))
        self.assertEqual(list((self.storage.root / 'staging').iterdir()), [])

    def test_identical_bytes_keep_two_contexts_and_grants_separate(self):
        self.run_batch([self.record(rid='A'), self.record('另一个项目/同一合同.pdf', rid='B')])
        self.assertEqual(SourceAsset.objects.count(), 1)
        evidence = list(Evidence.objects.order_by('occurrence__registry_id'))
        SourceGrant.objects.create(user=self.reader, occurrence=evidence[0].occurrence)
        with open_evidence(evidence[0].id, user=self.reader, storage=self.storage) as stream:
            self.assertEqual(stream.read(), pdf())
        self.error('evidence_unavailable', lambda: open_evidence(evidence[1].id, user=self.reader, storage=self.storage))

    def test_same_filename_different_content_is_two_assets(self):
        self.run_batch([self.record('甲/合同.pdf', pdf('one'), 'A'), self.record('乙/合同.pdf', pdf('two'), 'B')])
        self.assertEqual(SourceAsset.objects.count(), 2)

    def test_occurrence_conflict_leaves_original_identity_unchanged(self):
        old = self.record(); self.run_batch([old])
        new = self.record(content=pdf('changed'))
        failed = receipt(self.run_batch([new]))['items'][0]
        self.assertEqual(failed['error_code'], 'occurrence_identity_conflict')
        self.assertEqual(SourceOccurrence.objects.get().asset.sha256, old['sha256'])
        self.assertEqual(SourceAsset.objects.count(), 1)  # New DB asset rolled back; blob retained for retry.

    def test_one_bad_item_does_not_block_good_item(self):
        missing = self.record(rid='bad'); (self.source / missing['path']).unlink()
        good = self.record('正常.pdf', rid='good')
        batch = self.run_batch([missing, good])
        self.assertEqual(batch.state, 'partial')
        self.assertEqual([v['error_code'] for v in receipt(batch)['items']], ['source_missing', ''])
        self.assertEqual(SourceOccurrence.objects.count(), 1)

    def test_modified_original_rejected_and_source_not_written(self):
        record = self.record(); path = self.source / record['path']; path.write_bytes(pdf('tampered'))
        before = path.read_bytes()
        result = receipt(self.run_batch([record]))['items'][0]
        self.assertEqual(result['error_code'], 'source_fingerprint_mismatch')
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(SourceAsset.objects.count(), 0)
        self.assertFalse(any((self.storage.root / 'staging').iterdir()))

    def test_format_mismatch_and_corrupt_zip_isolated(self):
        xlsx = zipped({'[Content_Types].xml': '<Types/>', 'xl/workbook.xml': '<workbook/>'})
        records = [self.record('wrong.pdf', xlsx, 'A'), self.record('bad.xlsx', b'PKbroken', 'B', '.xlsx'),
                   self.record('正确.xlsx', xlsx, 'C', '.xlsx')]
        result = receipt(self.run_batch(records))['items']
        self.assertEqual([r['error_code'] for r in result], ['format_extension_mismatch', 'corrupt_archive', ''])

    def test_malicious_archive_paths_and_symlink_never_extracted(self):
        for n, member in enumerate(['../escape', '/escape', 'C:/escape', 'safe/../../escape', 'file:ads', 'safe\\..\\escape']):
            with self.subTest(member=member):
                record = self.record(f'{n}.zip', zipped({member: 'bad'}), str(n), '.zip')
                self.assertEqual(receipt(self.run_batch([record]))['items'][0]['error_code'], 'unsafe_path')
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            item = zipfile.ZipInfo('link'); item.create_system = 3; item.external_attr = 0o120777 << 16
            archive.writestr(item, '../escape')
        record = self.record('link.zip', stream.getvalue(), 'link', '.zip')
        self.assertEqual(receipt(self.run_batch([record]))['items'][0]['error_code'], 'archive_link')
        self.assertFalse((self.root / 'escape').exists())

    def test_archive_size_guard(self):
        with io.BytesIO() as stream:
            with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr('large', b'0' * 1000000)
            record = self.record('bomb.zip', stream.getvalue(), 'bomb', '.zip')
        self.assertEqual(receipt(self.run_batch([record]))['items'][0]['error_code'], 'archive_limit')

    def test_path_boundary(self):
        for path in ['../x', 'C:\\x', '\\\\host\\share\\x', '/x', 'a//b', 'a/./b', 'file:stream', 'NUL.pdf', 'x. /y']:
            with self.subTest(path=path):
                self.error('unsafe_path', lambda: beneath(self.source, path))
        self.assertEqual(safe_relative('中文 空格/合同.pdf'), ['中文 空格', '合同.pdf'])

    def test_windows_junction_rejected(self):
        import os, subprocess
        if os.name != 'nt':
            self.skipTest('Windows junction test')
        outside = self.root / 'outside'; outside.mkdir()
        junction = self.source / 'junction'
        # Test-only creation through cmd built-in; no filesystem delete through cmd.
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(junction), str(outside)], check=True, capture_output=True)
        try:
            self.error('linked_path', lambda: beneath(self.source, 'junction/secret.pdf'))
        finally:
            junction.rmdir()  # Removes junction itself, not target contents.

    def test_long_nonascii_original_path_preserved(self):
        name = '/'.join(['资料 路径' + str(n) for n in range(28)]) + '/合同.pdf'
        record = self.record(name)
        self.assertGreater(len(str(self.source / name)), 260)
        batch = self.run_batch([record])
        self.assertEqual(batch.state, 'complete')
        self.assertEqual(SourceOccurrence.objects.get().original_path, name)

    def test_permission_revocation_disabled_unknown_and_superuser(self):
        self.run_batch([self.record()]); evidence = Evidence.objects.get()
        grant = SourceGrant.objects.create(user=self.reader, occurrence=evidence.occurrence)
        with open_evidence(evidence.id, user=self.reader, storage=self.storage):
            pass
        grant.revoked_at = timezone.now(); grant.save()
        self.error('evidence_unavailable', lambda: open_evidence(evidence.id, user=self.reader, storage=self.storage))
        grant.revoked_at = None; grant.save(); self.reader.is_active = False
        self.error('evidence_unavailable', lambda: open_evidence(evidence.id, user=self.reader, storage=self.storage))
        admin = User.objects.create_superuser(username='fixture-superuser', password='fixture-only')
        for user, eid in [(admin, evidence.id), (AnonymousUser(), evidence.id), (self.reader, uuid.uuid4()), (admin, 'bad')]:
            self.error('evidence_unavailable', lambda: open_evidence(eid, user=user, storage=self.storage))

    def test_corrupted_controlled_copy_refused_and_not_repaired(self):
        record = self.record(); self.run_batch([record]); evidence = Evidence.objects.get()
        SourceGrant.objects.create(user=self.reader, occurrence=evidence.occurrence)
        asset = evidence.occurrence.asset
        path = self.storage.root / asset.storage_key; path.write_bytes(b'corrupt')
        self.error('controlled_copy_corrupt', lambda: open_evidence(evidence.id, user=self.reader, storage=self.storage))
        result = receipt(self.run_batch([record]))['items'][0]
        self.assertEqual(result['error_code'], 'controlled_copy_corrupt')
        self.assertEqual(path.read_bytes(), b'corrupt')

    def test_arbitrary_storage_key_refused_before_file_read(self):
        record = self.record(); self.run_batch([record]); evidence = Evidence.objects.get()
        SourceGrant.objects.create(user=self.reader, occurrence=evidence.occurrence)
        asset = evidence.occurrence.asset; asset.storage_key = '../originals/secret'; asset.save()
        self.error('invalid_storage_key', lambda: open_evidence(evidence.id, user=self.reader, storage=self.storage))

    def test_request_and_actor_idempotency_conflicts(self):
        record = self.record(); key = uuid.uuid4(); self.run_batch([record], key)
        self.error('idempotency_conflict', lambda: self.run_batch([{**record, 'id': 'other'}], key))
        self.reader.user_permissions.add(Permission.objects.get(codename='add_sourceasset', content_type__app_label='core'))
        self.error('idempotency_conflict', lambda: self.run_batch([record], key, self.reader))
        self.error('duplicate_registry_id_in_batch', lambda: self.run_batch([record, record]))

    def test_import_requires_permission_and_does_not_grant_read_or_approve(self):
        self.error('import_permission_required', lambda: self.run_batch([self.record()], actor=self.reader))
        self.run_batch([self.record()]); evidence = Evidence.objects.get()
        self.error('evidence_unavailable', lambda: open_evidence(evidence.id, user=self.actor, storage=self.storage))
        self.assertEqual(SourceGrant.objects.count(), 0)
        from backend.core.models import PriceRevision, PricePublication
        self.assertEqual((PriceRevision.objects.count(), PricePublication.objects.count()), (0, 0))

    def test_failed_batch_is_frozen_new_key_retries(self):
        record = self.record(); path = self.source / record['path']; path.unlink(); key = uuid.uuid4()
        batch = self.run_batch([record], key); self.assertEqual(batch.state, 'failed')
        path.write_bytes(pdf())
        self.assertEqual(self.run_batch([record], key).state, 'failed')
        self.assertEqual(self.run_batch([record]).state, 'complete')
        old = ImportItem.objects.get(batch=batch); old.error_code = 'changed'
        with self.assertRaises(ValidationError):
            old.save()

    def test_whole_file_locator_is_explicit_not_a_fake_page(self):
        self.run_batch([self.record()]); evidence = Evidence.objects.get()
        self.assertEqual(evidence.locator, {'kind': 'file'})
        self.assertEqual(evidence.extraction_method, 'registration_only')
        self.assertIsNone(evidence.raw_text)

    def test_blob_survives_db_failure_and_retry_reuses_it(self):
        from unittest.mock import patch
        record = self.record()
        with patch('backend.ingestion.registry.Evidence.objects.get_or_create', side_effect=ValidationError('fixture crash')):
            batch = self.run_batch([record])
        self.assertEqual(receipt(batch)['items'][0]['error_code'], 'invalid_record')
        self.assertEqual(SourceAsset.objects.count(), 0)
        with self.storage.open_verified(self.storage.key(record['sha256']), record['sha256'], record['bytes']):
            pass
        self.assertEqual(self.run_batch([record]).state, 'complete')
        self.assertEqual(len(list((self.storage.root / 'objects').rglob('*' + record['sha256']))), 1)

    def test_invalid_manifest_is_refused_before_receipt_or_copy(self):
        record = self.record()
        for change in [{'sha256': 'bad'}, {'id': 'x' * 161}, {'bytes': True}, {'path': None}]:
            self.error('invalid_request', lambda: self.run_batch([{**record, **change}]))
        self.assertEqual(ImportBatch.objects.count(), 0)

    def test_finished_batch_identity_and_state_cannot_be_overwritten(self):
        batch = self.run_batch([self.record()]); batch.state = 'running'
        with self.assertRaises(ValidationError):
            batch.save()
        batch.refresh_from_db(); batch.namespace = 'other'
        with self.assertRaises(ValidationError):
            batch.save()

    def test_database_disabled_user_cannot_use_cached_active_object(self):
        self.run_batch([self.record()]); evidence = Evidence.objects.get()
        SourceGrant.objects.create(user=self.reader, occurrence=evidence.occurrence)
        User.objects.filter(pk=self.reader.pk).update(is_active=False)
        self.assertTrue(self.reader.is_active)  # stale in-memory principal
        self.error('evidence_unavailable', lambda: open_evidence(evidence.id, user=self.reader, storage=self.storage))

    def test_whole_file_entry_is_not_price_field_proof(self):
        from scripts.model.map_candidates import seed_candidates
        from backend.core.models import PriceRevision, publication_blockers
        seed_candidates()
        price = PriceRevision.objects.first()
        occurrence = price.primary_evidence.occurrence
        whole = Evidence.objects.create(occurrence=occurrence, key='fixture-whole', locator_raw='whole file',
            locator={'kind': 'file'}, extraction_method='registration_only', extraction_version='fixture')
        price.field_evidence = {'price': str(whole.id)}
        self.assertIn('field_evidence_needs_specific_locator:price', publication_blockers(price))
