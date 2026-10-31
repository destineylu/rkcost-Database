"""T05 real candidate round-trip and negative constraints in an ephemeral SQLite DB."""
import copy
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from datetime import date
from decimal import Decimal

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument('--output', default='docs/data-model/verification.json')
args = parser.parse_args()
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).parent))
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_test'
sys.stdout.reconfigure(encoding='utf8')
import django
django.setup()
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, transaction, IntegrityError
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from backend.core.models import *
from backend.core.validation import canonical_digest, exact_decimal, typed_attributes, locator_contract
from map_candidates import seed_candidates, read

checks = []
def check(name, value):
    checks.append({'name': name, 'passed': bool(value)})
    if not value:
        raise AssertionError(name)

def rejects(name, action, exception=ValidationError):
    try:
        with transaction.atomic(): action()
    except exception:
        check(name, True)
    else:
        check(name, False)

call_command('migrate', verbosity=0)
baseline = seed_candidates()
check('real rows mapped across 3 contract clusters', baseline['clusters'] == 3 and baseline['contracts'] == 3 and baseline['revisions'] == 345)
check('four zones keep A5 categories separate', baseline['zones'] == 4)
check('repeat same candidate mapping adds no facts', seed_candidates() == baseline)
rows = read('eval/candidates/price-records.json')
versions = {r.input_key: r for r in PriceRevision.objects.select_related('line__zone', 'line__contract__cluster', 'primary_evidence__occurrence__asset')}
for raw in rows:
    stored = versions[raw['id']]
    check('round trip raw/typed/provenance ' + raw['id'],
          stored.source_snapshot == raw and stored.snapshot_sha256 == canonical_digest(raw) and
          stored.unit_price_raw == raw['unit_price_raw'] and stored.unit_price_value == exact_decimal(raw['unit_price_raw']) and
          stored.quantity_raw == raw['quantity_raw'] and stored.quantity_value == exact_decimal(raw['quantity_raw']) and
          stored.amount_raw == raw['amount_raw'] and stored.amount_value == exact_decimal(raw['amount_raw']) and
          stored.primary_evidence.occurrence.asset.sha256 == raw['evidence']['sha256'] and
          stored.primary_evidence.locator_raw == raw['evidence']['locator'] and
          stored.line.zone.business_category == raw['business_category_candidate'] and
          stored.line.contract.cluster.key == raw['cluster_id'])
check('seven unknown prices stay null', PriceRevision.objects.filter(unit_price_value__isnull=True).count() == 7)
check('summary never stored as original text', all(r.name_raw is None and r.specification_raw is None and r.primary_evidence.raw_text is None for r in versions.values() if r.text_kind == 'visual_summary_not_verbatim'))
check('known codes reused at different rows remain distinct', PriceRevision.objects.filter(code_raw='030703011002').count() >= 4)
check('no publication/review/production account manufactured', PricePublication.objects.count() == ReviewDecision.objects.count() == get_user_model().objects.count() == 0)
check('all 345 candidate prices have publication blockers', all(publication_blockers(r) for r in versions.values()))

User = get_user_model(); actor = User.objects.create_user(username='T05-synthetic-actor', password=None)
other = User.objects.create_user(username='T05-synthetic-other', password=None)
frame = ContractVersion.objects.get(cluster__key='framework-086')
first = versions['F2141-BOQ-r8']; evidence = first.primary_evidence
check('no grant denies source view', not can_view_evidence(actor, evidence))
grant = SourceGrant.objects.create(user=actor, occurrence=evidence.occurrence)
check('explicit grant permits that occurrence', can_view_evidence(actor, evidence))
duplicate_occ = SourceOccurrence.objects.create(asset=evidence.occurrence.asset, registry_namespace='T05-synthetic-fixtures',
                                                registry_id='duplicate-context', original_path='__fixture_context_only__')
duplicate_ev = Evidence.objects.create(occurrence=duplicate_occ, key='dup-fixture', locator_raw='B1',
                                       locator={'kind': 'body', 'block': 'B1'}, extraction_method='synthetic', extraction_version='fixture')
check('same bytes do not inherit occurrence permission', not can_view_evidence(actor, duplicate_ev))
grant.revoked_at = timezone.now(); grant.save()
check('revoked grant denies source view', not can_view_evidence(actor, evidence))
grant.revoked_at = None; grant.can_review = True; grant.save()
actor.is_active = False; actor.save()
check('disabled identity denies source view', not can_view_evidence(actor, evidence))
actor.is_active = True; actor.save()
asset = evidence.occurrence.asset; old_size = asset.size_bytes; asset.size_bytes += 1
rejects('content identity cannot be rewritten', asset.save); asset.refresh_from_db()
check('failed content mutation keeps original identity', asset.size_bytes == old_size)

original_name = first.name_candidate
first.name_candidate = 'synthetic mutation'
rejects('cannot overwrite existing price snapshot', lambda: first.save())
first.refresh_from_db()
check('rejected overwrite preserves v1', first.name_candidate == original_name)
correction = copy.copy(first); correction.pk = None; correction._state = copy.copy(first._state); correction._state.adding = True
correction.id = uuid.uuid4(); correction.revision = 2; correction.supersedes = first
correction.source_snapshot = {**copy.deepcopy(first.source_snapshot), 'test_fixture_only': True, 'correction_reason': 'synthetic revision fixture'}
correction.snapshot_sha256 = canonical_digest(correction.source_snapshot); correction.name_candidate = 'synthetic corrected candidate'; correction.save()
check('correction creates v2 without overwriting v1', correction.supersedes_id == first.pk and PriceRevision.objects.filter(line=first.line).count() == 2)
rejects('version correction cannot cross logical line', lambda: PriceRevision(line=versions['F2142-BOQ-r8'].line, revision=3, supersedes=first).clean())
correction.unit_price_value = Decimal('1'); rejects('raw numeric mismatch rejected', correction.full_clean); correction.refresh_from_db()
correction.field_evidence = {**correction.field_evidence, 'price': 'invented-evidence'}
check('invented proof pointer blocks publication', 'field_evidence_invalid:price' in publication_blockers(correction))
correction.refresh_from_db()
rejects('draft price cannot erase price through update', lambda: first.delete())

for value in [1.5, True, 'NaN', 'Infinity', 'bad']:
    rejects('invalid decimal input ' + repr(value), lambda value=value: exact_decimal(value))
check('decimal does not pass through float', exact_decimal('0.0237') == Decimal('0.0237'))
rejects('flat unconfirmed attribute not accepted as typed fact', lambda: typed_attributes({'DN': 'DN20'}))
rejects('unknown attribute cannot hold inferred value', lambda: typed_attributes({'DN': {'state': 'unknown', 'value': 'DN20'}}))
rejects('confirmed attribute requires provenance', lambda: typed_attributes({'DN': {'state': 'confirmed', 'value': 'DN20'}}))
rejects('PDF locator zero rejected', lambda: locator_contract({'kind': 'pdf', 'page': 0}))
rejects('Excel locator requires a worksheet', lambda: locator_contract({'kind': 'excel', 'cell_range': 'G8'}))

def request(**changes):
    base = {'revision': 1, 'actor': actor, 'intent': 'framework_draft', 'raw_description': 'synthetic test request', 'agreement_version': frame}
    return RequestSnapshot.objects.create(**{**base, **changes})

unknown = request()
check('unknown request quantity is null', unknown.quantity_value is None)
rejects('unknown quantity cannot be zero', lambda: request(quantity_raw='0', quantity_value=Decimal('0')))
rejects('floating point input rejected before model coercion', lambda: request(quantity_raw='1.5', quantity_value=1.5, quantity_state='provided_unconfirmed'))
rejects('request raw/value mismatch rejected', lambda: request(quantity_raw='2', quantity_value=Decimal('1'), quantity_state='provided_unconfirmed'))
rejects('unproved confirmed zero rejected', lambda: request(quantity_raw='0', quantity_value=Decimal('0'), quantity_state='confirmed_zero'))
zero = request(quantity_raw='0', quantity_value=Decimal('0'), quantity_state='confirmed_zero',
               confirmation_actor=actor, confirmed_at=timezone.now(), measurement_evidence=evidence, zero_reason='synthetic fixture: not performed')
check('confirmed zero represented separately from unknown', zero.quantity_value == 0 and zero.quantity_state == 'confirmed_zero')
rejects('negative confirmed quantity needs future adjustment path', lambda: request(quantity_raw='-2', quantity_value=Decimal('-2'), quantity_state='confirmed',
          confirmation_actor=actor, confirmed_at=timezone.now(), measurement_evidence=evidence))
rejects('nan typed model quantity rejected', lambda: request(quantity_raw='NaN', quantity_value=Decimal('NaN'), quantity_state='provided_unconfirmed'))
rejects('28,10 precision exceeded is rejected not rounded', lambda: request(quantity_raw='0.00000000001', quantity_value=Decimal('0.00000000001'), quantity_state='provided_unconfirmed'))
for n in [1, 2]:
    WorkOrder.objects.create(key=f'T05-synthetic-WO-{n}', agreement=frame, request=unknown)
check('one framework version supports multiple work orders', WorkOrder.objects.filter(agreement=frame).count() == 2)
rejects('restoration contract cannot serve as framework work order', lambda: WorkOrder.objects.create(key='T05-bad', agreement=first.line.contract, request=unknown))
work = WorkOrder.objects.get(key='T05-synthetic-WO-1')
draft = SettlementDraft.objects.create(work_order=work, revision=1)
pending = SettlementLine.objects.create(draft=draft, position=1, request=unknown, readiness_reasons=['missing_price', 'missing_quantity'])
check('missing price line and total remain null', pending.price_id is None and pending.amount_value is None and draft.total_value is None)
rejects('one settlement cannot select a price from another agreement', lambda: SettlementLine.objects.create(draft=draft, position=2, request=unknown, price=first))
rejects('no total before calculation/readiness service', lambda: SettlementDraft.objects.create(work_order=work, revision=2, total_value=Decimal('0')))

label = {'test_fixture_only': True, 'outcome': 'not_a_business_approval'}
review = ReviewDecision.objects.create(price=first, reviewer=actor, slot='review_1', outcome='accept', label=label,
                                      label_sha256=canonical_digest(label), reason='synthetic validation fixture', evidence=evidence)
rejects('second label needs a different reviewer', lambda: ReviewDecision.objects.create(price=first, reviewer=actor, slot='review_2', outcome='accept',
        label=label, label_sha256=canonical_digest(label), reason='synthetic', evidence=evidence))
rejects('no review grant rejects second identity', lambda: ReviewDecision.objects.create(price=first, reviewer=other, slot='review_2', outcome='accept',
        label=label, label_sha256=canonical_digest(label), reason='synthetic', evidence=evidence))
SourceGrant.objects.create(user=other, occurrence=evidence.occurrence, can_review=True)
review2 = ReviewDecision.objects.create(price=first, reviewer=other, slot='review_2', outcome='accept', label=label,
                                       label_sha256=canonical_digest(label), reason='synthetic fixture', evidence=evidence)
rejects('two accepted fixture labels cannot publish unready source price', lambda: PricePublication.objects.create(price=first, review_1=review,
        review_2=review2, approver=other, authority_evidence=evidence, approved_scope={'use': 'synthetic-only'}, approved_snapshot_sha256=first.snapshot_sha256))
check('negative publication attempt creates no release', PricePublication.objects.count() == 0)

# Exercise actual database constraints without relying on model.full_clean().
rejects('DB rejects duplicate registry occurrence', lambda: SourceOccurrence.objects.bulk_create([SourceOccurrence(asset=evidence.occurrence.asset,
        registry_namespace='inventory-v1', registry_id=evidence.occurrence.registry_id, original_path='synthetic duplicate')]), IntegrityError)
rejects('DB rejects inconsistent unknown quantity', lambda: RequestSnapshot.objects.bulk_create([RequestSnapshot(revision=1, actor=actor,
        intent='line_reference', raw_description='synthetic', quantity_value=Decimal('0'), quantity_state='unknown')]), IntegrityError)
rejects('DB rejects a second price version number', lambda: PriceRevision.objects.filter(pk=correction.pk).update(revision=1), IntegrityError)
rejects('DB protects referenced evidence deletion', lambda: connection.cursor().execute('DELETE FROM core_evidence WHERE id = %s', [evidence.pk.hex]), IntegrityError)

before_rollback = list(connection.introspection.table_names())
executor = MigrationExecutor(connection); executor.migrate([('core', None)])
check('core migration rollback removes core tables', not any(t.startswith('core_') for t in connection.introspection.table_names()))
executor = MigrationExecutor(connection); executor.migrate(executor.loader.graph.leaf_nodes('core'))
check('core migration can reapply on empty schema', all(m._meta.db_table in connection.introspection.table_names() for m in apps.get_app_config('core').get_models()))

report = {'task': 'T05', 'database': 'SQLite in-memory; PostgreSQL not executed', 'checks_passed': len(checks), 'checks': checks,
          'real_candidate_mapping': baseline, 'raw_native_or_scan_candidate_roundtrips': len(rows), 'approved_real_prices': 0,
          'test_identities_and_reviews': 'synthetic; existed only in the temporary memory database, removed by rollback/process exit',
          'migration_forward_backward_reapply': True, 'PostgreSQL_precision_concurrency_restore_verified': False,
          'input_sha256': {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in ['eval/candidates/price-records.json', 'eval/candidates/build-manifest.json', 'eval/candidates/a5-project.json']}}
(ROOT / args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k not in ['checks', 'input_sha256']}, ensure_ascii=False))
