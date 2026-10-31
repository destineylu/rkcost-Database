"""Run the selected 20 original files through T06 registry. Explicit local sandbox.

No business accounts, source grants, prices, reviews or approvals are created.
The technical importer has an unusable password and cannot read registered files.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_registry'
(ROOT / 'runtime/registry').mkdir(parents=True, exist_ok=True)
import django
django.setup()
from django.contrib.auth.models import Permission, User
from django.core.management import call_command
from backend.core.models import (Evidence, ImportBatch, ImportItem, PricePublication, PriceRevision,
                                 SourceAsset, SourceGrant, SourceOccurrence)
from backend.ingestion.registry import import_batch, receipt
from backend.ingestion.storage import LocalStorage, beneath, digest_stream

call_command('migrate', verbosity=0)
manifest_path = ROOT / 'eval/candidates/build-manifest.json'
manifest_bytes = manifest_path.read_bytes()
manifest = json.loads(manifest_bytes)
records = list(manifest['source_originals'].values())
actor, created = User.objects.get_or_create(username='system-t06-registry-importer', defaults={'is_staff': False})
if created:
    actor.set_unusable_password(); actor.save()
if actor.has_usable_password() or actor.is_staff or actor.is_superuser:
    raise RuntimeError('Technical importer identity was modified; do not reuse it silently')
actor.user_permissions.add(Permission.objects.get(codename='add_sourceasset', content_type__app_label='core'))
storage = LocalStorage(ROOT / 'runtime/registry/evidence')


def original_hashes():
    result = {}
    for record in records:
        with beneath(ROOT, record['path']).open('rb') as stream:
            sha, size = digest_stream(stream)
        assert (sha, size) == (record['sha256'], record['bytes']), record['id']
        result[record['id']] = {'sha256': sha, 'bytes': size}
    return result


def counts():
    return {model.__name__: model.objects.count() for model in
            [SourceAsset, SourceOccurrence, Evidence, ImportBatch, ImportItem, SourceGrant, PriceRevision, PricePublication]}


before = original_hashes()
key = uuid.uuid5(uuid.NAMESPACE_URL, 'T06-pilot:' + hashlib.sha256(manifest_bytes).hexdigest())
batch = import_batch(records=records, namespace='inventory-v1', idempotency_key=key,
                     actor=actor, source_root=ROOT, storage=storage)
assert batch.state == 'complete', receipt(batch)
first_counts = counts()
replay = import_batch(records=records, namespace='inventory-v1', idempotency_key=key,
                      actor=actor, source_root=ROOT, storage=storage)
assert receipt(batch) == receipt(replay) and first_counts == counts()
# A separate request/batch also leaves content, occurrences and evidence unchanged.
second = import_batch(records=records, namespace='inventory-v1',
    idempotency_key=uuid.uuid5(key, 'independent-rerun'), actor=actor, source_root=ROOT, storage=storage)
assert second.state == 'complete'
for field in ['SourceAsset', 'SourceOccurrence', 'Evidence']:
    assert counts()[field] == first_counts[field]
copy_checks = []
for item in receipt(batch)['items']:
    asset = Evidence.objects.get(pk=item['evidence_id']).occurrence.asset
    with storage.open_verified(asset.storage_key, asset.sha256, asset.size_bytes):
        pass
    copy_checks.append({'source_id': item['registry_id'], 'verified_sha256': asset.sha256,
                        'bytes': asset.size_bytes, 'format_signature': asset.extension})
after = original_hashes()
assert before == after
assert counts()['PriceRevision'] == counts()['PricePublication'] == counts()['SourceGrant'] == 0
result = {'task': 'T06', 'environment': 'explicit local SQLite registry; not production PostgreSQL or website',
    'manifest_sha256': hashlib.sha256(manifest_bytes).hexdigest(), 'selected_originals': len(records),
    'total_bytes': sum(r['bytes'] for r in records), 'originals_unchanged': before == after,
    'same_key_replay_added_objects': 0, 'new_batch_added_assets_occurrences_evidence': 0,
    'counts': counts(), 'business_approved_prices': 0, 'whole_file_not_parsed_evidence': len(records),
    'source_grants_created': 0, 'copy_checks': copy_checks, 'receipt': receipt(batch)}
output = ROOT / 'docs/ingestion/pilot-verification.json'; output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(json.dumps({k: v for k, v in result.items() if k not in ['copy_checks', 'receipt']}, ensure_ascii=False))
