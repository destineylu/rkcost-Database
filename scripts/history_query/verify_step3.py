"""Real lookup plus isolated exclusion checks; no production business writes."""
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import uuid
from contextlib import closing, ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['WORKBENCH_MODE'] = 'registry'
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.test import Client, override_settings
from django.test.utils import setup_test_environment
from django.utils import timezone
from backend.core.models import PriceDraftRevision, SourceGrant
from backend.core.validation import canonical_digest
from backend.pricing.access import authorized_candidate
from backend.pricing.history_query import search_history, INSUFFICIENT
from backend.pricing.real_loop import save_review
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture

OUT = ROOT / 'docs/real-history-step-3'
QUERY = 'A座 装修恢复 天棚'
KEY = 'F2218-BOQ-r9'
checks = []


def check(name, passed):
    assert passed, name
    checks.append({'check': name, 'passed': True})


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


before = {'registry': capture('registry'), 'demo': capture('demo')}
rk = get_user_model().objects.get(username='RK')
actual = search_history(rk, QUERY)
records = [r for c in actual['cases'] for r in c['records']]
check('actual production query returns exactly one confirmed case and price',
      actual['case_count'] == actual['price_count'] == actual['eligible_count'] == 1 and records[0]['candidate_id'] == KEY)
draft = PriceDraftRevision.objects.get(pk=records[0]['revision_id'])
check('actual output comes from latest RK human decision', draft.actor.username == 'RK'
      and draft.snapshot['real_review']['status'] == 'HUMAN_CONFIRMED'
      and not PriceDraftRevision.objects.filter(supersedes=draft).exists())
check('all six output price facts exactly equal human saved values',
      all(f['value'] == draft.snapshot['real_review']['fields'][f['key']]['value'] for f in records[0]['prices']))
check('unknown context remains absent with explicit state', all(f['value'] is None and f['state'] == 'unknown' for f in records[0]['context']))
check('each query keyword has a specific confirmed-field reason',
      [r['term'] for r in records[0]['match_reasons']] == actual['terms']
      and all(draft.snapshot['real_review']['fields'][m['field']]['state'] == 'confirmed'
              for r in records[0]['match_reasons'] for m in r['matches']))
check('lookup leaves publication and settlement flags false',
      records[0]['historical_reference_ready'] is False and records[0]['settlement_approved'] is False)
check('pending and NEEDS_REVIEW candidates excluded', not {'F2141-BOQ-r9', 'F2146-BOQ-r12'} & {r['candidate_id'] for r in records})
check('wrong floor returns no confirmed case', search_history(rk, 'A座9层 装修恢复')['case_count'] == 0)
check('all terms required rather than OR matching', search_history(rk, QUERY + ' 不存在的清单名称')['price_count'] == 0)
check('blank query does not return every confirmed record', not search_history(rk, ' ')['executed'] and search_history(rk, ' ')['cases'] == [])

setup_test_environment()
with tempfile.TemporaryDirectory(prefix='rk-history-step-3-') as folder, ExitStack() as cleanup:
    cleanup.callback(connections.close_all)
    temp = Path(folder)
    with closing(sqlite3.connect(ROOT / 'runtime/registry/registry.sqlite3')) as source, closing(sqlite3.connect(temp / 'registry.sqlite3')) as target:
        source.backup(target)
    shutil.copytree(ROOT / 'runtime/registry/price-candidates', temp / 'price-candidates')
    shutil.copytree(ROOT / 'runtime/registry/evidence', temp / 'evidence')
    connections.close_all()
    connections['default'].settings_dict['NAME'] = temp / 'registry.sqlite3'
    settings.DATABASES['default']['NAME'] = temp / 'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp, ALLOWED_HOSTS=['testserver', '127.0.0.1']):
        rk = get_user_model().objects.get(username='RK')
        client = Client(enforce_csrf_checks=True)
        check('anonymous query requires existing login', client.get('/historical-cases/', {'q': QUERY}).status_code == 302)
        client.force_login(rk)
        page = client.get('/historical-cases/', {'q': QUERY})
        check('real result HTML is usable and exact', page.status_code == 200
              and page.context['result']['price_count'] == 1
              and all(s in page.content.decode() for s in ['49.57', '961.66', '天棚喷刷涂料新做', 'RK', 'A座5层']))
        check('displayed human timestamp uses client timezone', records[0]['confirmed_at_local'].strftime('%Y-%m-%d %H:%M:%S') in page.content.decode()
              and 'America/Los_Angeles' in page.content.decode())
        check('HTML explicitly distinguishes historical facts from current quote', all(s in page.content.decode()
              for s in [INSUFFICIENT, '不是当前合理价格', '合同权威/版本适用性没有因此获得批准', '未知 / 尚未确认']))
        check('historical query link is in real navigation', 'href="/historical-cases/"' in page.content.decode())
        fresh = Client(); fresh.force_login(rk)
        reopened = fresh.get('/historical-cases/', {'q': QUERY})
        check('new session query returns identical data', reopened.context['result'] == page.context['result'])
        check('empty match response states insufficiency', INSUFFICIENT in client.get('/historical-cases/', {'q': 'A座9层 装修恢复'}).content.decode())
        check('POST cannot write through read-only query', client.post('/historical-cases/', {'q': QUERY}).status_code in (403, 405))
        check('overlong query rejected', client.get('/historical-cases/', {'q': '天' * 201}).status_code == 400)
        check('too many terms rejected', client.get('/historical-cases/', {'q': ' '.join(str(n) for n in range(9))}).status_code == 400)
        unsafe = '<script>alert(1)</script>'
        escaped = client.get('/historical-cases/', {'q': unsafe}).content.decode()
        check('input HTML escaped', unsafe not in escaped and '&lt;script&gt;' in escaped)
        row = page.context['result']['cases'][0]['records'][0]
        for pid in dict.fromkeys([f['evidence_id'] for f in row['prices']] + [row['contract_evidence_id']]):
            check('result evidence reachable ' + pid, client.get('/evidence/' + pid + '/').status_code == 200)
        original = client.get('/evidence/' + row['row_evidence_id'] + '/download/')
        check('result original download matches source SHA', original.status_code == 200
              and hashlib.sha256(b''.join(original.streaming_content)).hexdigest() == row['source_sha256'])
        check('saved human revision reachable', client.get('/price-candidates/' + KEY + '/human-review/').status_code == 200)
        with override_settings(WORKBENCH_MODE='demo'):
            check('demo environment cannot use formal query', client.get('/historical-cases/', {'q': QUERY}).status_code == 404)

        latest = PriceDraftRevision.objects.get(pk=row['revision_id'])
        def mutation(name, change):
            with transaction.atomic():
                snapshot = copy.deepcopy(latest.snapshot)
                change(snapshot)
                PriceDraftRevision.objects.filter(pk=latest.pk).update(snapshot=snapshot, snapshot_sha256=canonical_digest(snapshot))
                check(name, search_history(rk, QUERY)['price_count'] == 0)
                transaction.set_rollback(True)

        def unconfirm_contract(snapshot):
            snapshot['real_review']['fields']['project_contract']['state'] = 'needs_review'
        mutation('unconfirmed row contract never admitted even with forged status', unconfirm_contract)
        mutation('program kind cannot impersonate a human price', lambda s: s['real_review'].update(actor_kind='program_preparation'))
        mutation('different contract identity cannot be mixed', lambda s: s['real_review']['baseline']['contract'].update(id='aa08b260-26a0-492f-8886-221493dc607d'))
        mutation('wrong field evidence excluded', lambda s: s['real_review']['fields']['unit_price_raw'].update(evidence_id=row['contract_evidence_id']))
        with transaction.atomic():
            PriceDraftRevision.objects.filter(pk=latest.pk).update(snapshot_sha256='0' * 64)
            check('corrupt snapshot excluded', search_history(rk, QUERY)['price_count'] == 0)
            transaction.set_rollback(True)
        with transaction.atomic():
            SourceGrant.objects.filter(user=rk).update(revoked_at=timezone.now())
            check('revoked source access excluded', search_history(rk, QUERY)['price_count'] == 0)
            transaction.set_rollback(True)
        with transaction.atomic():
            entry = authorized_candidate(rk, KEY)
            fields = copy.deepcopy(latest.snapshot['real_review']['fields'])
            fields['name']['state'] = 'needs_review'
            save_review(rk, KEY, {'base_sha256': canonical_digest(entry['packet']), 'expected_revision_id': str(latest.id),
                'idempotency_key': str(uuid.uuid4()), 'fields': fields, 'unresolved': latest.snapshot['real_review']['unresolved'],
                'reason': '隔离副本验证：新修订转待核后不得回退旧确认，不是生产人工判断。', 'human_checked': True})
            check('new NEEDS_REVIEW supersedes old confirmation without fallback', search_history(rk, QUERY)['price_count'] == 0)
            transaction.set_rollback(True)
        with transaction.atomic():
            snapshot = copy.deepcopy(latest.snapshot)
            snapshot['real_review']['fields']['zone_candidate']['state'] = 'needs_review'
            PriceDraftRevision.objects.filter(pk=latest.pk).update(snapshot=snapshot, snapshot_sha256=canonical_digest(snapshot))
            check('pending scope not used for keyword match', search_history(rk, '1648㎡')['price_count'] == 0)
            transaction.set_rollback(True)
        check('negative tests rolled back, real cloned result restored', search_history(rk, QUERY)['cases'][0]['records'][0]['revision_id'] == str(latest.id))
    connections.close_all()

check('actual production business rows, accounts and demo unchanged',
      capture('registry') == before['registry'] and capture('demo') == before['demo'])
sources = json.loads((ROOT / 'docs/real-price-step-2/source-baseline.json').read_text(encoding='utf-8'))
check('27 original business files untouched', len(sources) == 27 and all(sha(v['original_path']) == v['original_sha256'] for v in sources.values()))
check('27 controlled copies untouched', all(sha(ROOT / 'runtime/registry/evidence' / v['storage_key']) == v['sha256'] for v in sources.values()))
report = {'query': QUERY, 'passed': len(checks), 'checks': checks, 'actual_production_result': actual,
          'limits': 'One current human-confirmed real observation, no publication or forecast. Negative conditions only in rollback transactions in a temporary real copy.',
          'production_business_writes': 0}
(OUT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
print(json.dumps({'passed': len(checks), 'query': QUERY, 'case_count': actual['case_count'], 'price_count': actual['price_count']}, ensure_ascii=False))
