"""Independent source/corpus checks and T03 rule-fixture replay, not business accuracy."""
import csv
import importlib.util
import json
import sys
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
sys.path.insert(0, str(ROOT / 'scripts/domain'))
from contract_reference import compatibility, normalize_unit, quantity_check
from build_candidates import sha, read

checks = []
def check(name, condition):
    checks.append({'name': name, 'passed': bool(condition)})
    if not condition:
        raise AssertionError(name)

rows = read('eval/candidates/price-records.json')
queries = read('eval/candidates/queries.json')
boundaries = read('eval/candidates/refusal-cases.json')
pairs = read('eval/candidates/comparison-pairs.json')
splits = read('eval/splits.json')
manifest = read('eval/candidates/build-manifest.json')
index = {r['id']: r for r in rows}
check('unique fact ids', len(index) == len(rows))
check('at least 200 nonnull price field candidates', sum(r['unit_price_raw'] is not None for r in rows) >= 200)
check('at least 30 query drafts', len(queries) >= 30)
check('at least 20 runnable boundary fixtures', len(boundaries) >= 20)
check('candidate only; zero approved rows', all(not r['business_approved'] and not r['publishable'] for r in rows))
check('zero approved metrics rather than fabricated accuracy', manifest['approved_price_count'] == 0 and manifest['real_submitted_request_count'] == 0)
check('six unknown framework prices plus one unknown scaffold price',
      {r['id'] for r in rows if r['unit_price_raw'] is None} ==
      {'F3529-3.84', 'F3529-3.85', 'F3529-3.86', 'F3529-3.87', 'F3529-3.115', 'F3529-3.145', 'F2219-BOQ-r35'})
check('no fabricated skipped source code 3.100', 'F3529-3.100' not in index)
latest_scope = read('data/gold/framework-086/supplement-03/row-review.json')
check('latest pending scan descriptions retained, no stale summary rollback',
      all(index['F3529-' + r['code']]['name'] == r['name_summary_candidate'] and
          index['F3529-' + r['code']]['specification'] == r['specification_summary_candidate'] for r in latest_scope))
check('latest scan row image paths all present', all((ROOT / r['row_image']).is_file() for r in rows if r['cluster_id'] == 'framework-086'))
check('A5 zone split is not independent project split',
      {r['cluster_id'] for r in rows if r['zone'] in ['506', '513-518']} == {'A5-mixed-contract'})
check('A5 mixed business categories retained',
      {r['business_category_candidate'] for r in rows if r['cluster_id'] == 'A5-mixed-contract'} == {'restoration', 'alteration'})
check('unseen holdout not falsely claimed', not splits['blind_holdout'] and splits['seal_status'] == 'not_sealed_not_business_gold')
dev = set(splits['development_cluster_ids']); hold = set(splits['acceptance_candidate_cluster_ids'])
check('cluster groups disjoint', not dev & hold)
check('every record assigned exactly once',
      Counter(rid for ids in splits['cluster_members'].values() for rid in ids) == Counter(index.keys()))
check('every query assigned exactly once',
      Counter(rid for ids in splits['query_members'].values() for rid in ids) == Counter(q['id'] for q in queries))
for cluster, ids in splits['cluster_members'].items():
    check('group membership ' + cluster, all(index[i]['cluster_id'] == cluster for i in ids))
for p, digest in splits['candidate_sha256'].items():
    check('candidate snapshot hash ' + p, sha(p) == digest)
for p, digest in manifest['inputs'].items():
    check('upstream artifact unchanged ' + p, sha(p) == digest)
for fid, source in manifest['source_originals'].items():
    check('original hash ' + fid, sha(source['path']) == source['sha256'])

hash_clusters = defaultdict(set)
for r in rows:
    evidence = r['evidence']
    check('evidence exists ' + r['id'], (ROOT / r['source_path']).is_file() and bool(evidence['locator']))
    check('source evidence hash registry ' + r['id'], evidence['sha256'] == manifest['source_originals'][evidence['source_id']]['sha256'])
    hash_clusters[evidence['sha256']].add(r['cluster_id'])
    check('normalized unit or explicit unknown ' + r['id'], normalize_unit(r['unit_raw']) == r['unit_normalized'])
    for key in ['quantity_raw', 'unit_price_raw', 'amount_raw']:
        v = r[key]
        check('decimal string/null ' + r['id'] + ':' + key,
              v is None or isinstance(v, str) and Decimal(v).is_finite())
check('selected price-source hashes never cross split clusters', all(len(c) == 1 for c in hash_clusters.values()))
registry = read('docs/plans/evidence/inventory.json')
for r in read('eval/candidates/duplicate-register.json'):
    actual = {s['id'] for s in registry if s['sha256'] == r['sha256']}
    check('registry duplicate lookup complete ' + r['source_id'], actual == {s['id'] for s in r['same_hash_registry_occurrences']})

# Reopen native files independently, compare saved cells, never recompute workbook formulas.
books = {}
try:
    for r in rows:
        if r['text_kind'] != 'original_saved_excel_cells':
            original = r['source_fact']
            check('scan price candidate preserved ' + r['id'], original['unit_price_raw'] == r['unit_price_raw'] and original['unit_raw'] == r['unit_raw'])
            check('scan transcription not upgraded to verbatim ' + r['id'], r['text_kind'] == 'visual_summary_not_verbatim')
            continue
        sid = r['evidence']['source_id']
        if sid not in books:
            books[sid] = openpyxl.load_workbook(ROOT / r['source_path'], read_only=True, data_only=True)
        original = r.get('source_fact', r)
        sheet = books[sid][original['worksheet']]; n = original['row']
        expected = [sheet.cell(n, c).value for c in range(3, 9)]
        actual = [r['name'], r['specification'], r['unit_raw'], r['quantity_raw'], r['unit_price_raw'], r['amount_raw']]
        for pos in [3, 4, 5]:
            expected[pos] = None if expected[pos] is None else str(expected[pos])
        check('six native source fields exact ' + r['id'], expected == actual)
    controls = read('eval/candidates/a5-controls.json')
    totals = {}
    for control in controls:
        group = [r for r in rows if r['evidence']['source_id'] == control['source_id']]
        total = sum((Decimal(r['amount_raw']) for r in group if r['amount_raw'] is not None), Decimal('0'))
        check('line sum matches saved subtotal ' + control['source_id'], total == Decimal(control['saved_subtotals'][0]['value']))
        totals[control['zone']] = totals.get(control['zone'], Decimal('0')) + total
    check('506 four professions reconcile', totals['506'] == Decimal('130883.64'))
    check('north four professions reconcile', totals['513-518'] == Decimal('417100.82'))
    project = read('eval/candidates/a5-project.json')
    source = manifest['source_originals']['F2225']
    book = openpyxl.load_workbook(ROOT / source['path'], read_only=True, data_only=True)
    try:
        for coord, v in project['overall_book']['cells'].items():
            check('A5 rollup original cell ' + coord, Decimal(str(book[project['overall_book']['main_sheet']][coord].value)) == Decimal(v))
    finally:
        book.close()
    check('BOQ zone sum matches contract subitems', sum(totals.values()) == Decimal('547984.46'))
    check('net tax gross exact, no extra included fees', Decimal('547984.46') + Decimal('52041.62') + Decimal('54002.35') == Decimal(project['amounts']['gross']))
    check('net gross split exact', Decimal(project['amounts']['net']) + Decimal(project['amounts']['tax']) == Decimal(project['amounts']['gross']))
finally:
    for book in books.values():
        book.close()

for q in queries:
    check('query source target exists ' + q['id'], all(t in index for t in q['proposed_relevant_ids']))
    target = index[q['proposed_relevant_ids'][0]]
    check('query evidence and split inherited ' + q['id'], q['evidence'] == target['evidence'] and q['cluster_id'] == target['cluster_id'])
    check('query draft never pretends to be approved ' + q['id'], not q['business_approved'] and q['label_status'] == 'engineering_draft_not_independent_gold')
for pair in pairs:
    check('comparison source pair exists ' + pair['id'], pair['left'] in index and pair['right'] in index)
    check('comparison evidence preserved ' + pair['id'], pair['evidence'] == [index[pair['left']]['evidence'], index[pair['right']]['evidence']])

replay = []
for fixture in boundaries:
    v = fixture['input']
    if fixture['kind'] == 'compatibility':
        result = compatibility(v['request'], v['candidate']); actual = result['compatibility']
        check('no numeric output ' + fixture['id'], result['price_output'] is None and result['settlement_total'] is None)
    else:
        kwargs = {k: value for k, value in v.items() if k not in ['quantity', 'state', 'unit']}
        actual = quantity_check(v['quantity'], v['state'], v['unit'], **kwargs)
    check('rule replay ' + fixture['id'], actual == fixture['expected'])
    replay.append({'id': fixture['id'], 'expected': fixture['expected'], 'actual': actual, 'passed': actual == fixture['expected']})

check('source scope conflict is flagged twice', all('T04-Q01' in index[i]['blocking_issue_ids'] for i in ['F2216-BOQ-r8', 'F2221-BOQ-r8']))
check('kg not silently mapped to another unit', all(r['unit_normalized'] is None and 'T04-Q03' in r['blocking_issue_ids'] for r in rows if r['unit_raw'] == 'kg'))
check('original unusual 1000m text is not corrected', all('1000m以内' in index[i]['specification'] and 'T04-Q04' in index[i]['blocking_issue_ids'] for i in ['F2219-BOQ-r10', 'F2224-BOQ-r9']))
check('unusual source power not auto corrected', '功率78kw' in index['F2219-BOQ-r8']['specification'] and 'T04-Q04' in index['F2219-BOQ-r8']['blocking_issue_ids'])
with (ROOT / 'eval/candidates/independent-review.csv').open(encoding='utf-8-sig', newline='') as f:
    reviews = list(csv.DictReader(f))
check('all review rows present and unique', len(reviews) == len(rows) + len(queries) + len(pairs) + len(boundaries) and len({r['item_id'] for r in reviews}) == len(reviews))
check('no human label fabricated', all(not any(r[k] for k in ['reviewer_1', 'reviewer_2', 'label_1', 'label_2', 'decision', 'approved_at']) for r in reviews))
check('no gold answers created', not list((ROOT / 'eval/gold').glob('*.json')))

# Exercise real generator guards in an isolated fixture directory; never touch human files.
spec = importlib.util.spec_from_file_location('t04_generator_fixture', ROOT / 'scripts/eval/build_candidates.py')
module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
with tempfile.TemporaryDirectory(prefix='t04-review-guard-') as tmp:
    module.ROOT = Path(tmp)
    for key, value in [('business_approved', True), ('reviewer_1', 'fixture-person'), ('decision', 'fixture-decision')]:
        target = Path(tmp) / 'checked.json'; original = json.dumps({'nested': {key: value}})
        target.write_text(original, encoding='utf8')
        try:
            module.write('checked.json', {}); blocked = False
        except ValueError:
            blocked = True
        check('guard reviewed JSON ' + key, blocked and target.read_text(encoding='utf8') == original)
    target = Path(tmp) / 'eval/candidates/independent-review.csv'; target.parent.mkdir(parents=True)
    original = 'item_id,label_1\nfixture,independent human label\n'; target.write_text(original, encoding='utf-8-sig')
    try:
        module.main(); blocked = False
    except ValueError:
        blocked = True
    check('bundle preflight blocks before input reads/mutations', blocked and target.read_text(encoding='utf-8-sig') == original)
    try:
        module.write_review('eval/candidates/independent-review.csv', [{'item_id': 'x', 'label_1': ''}]); blocked = False
    except ValueError:
        blocked = True
    check('CSV independent label guard', blocked and target.read_text(encoding='utf-8-sig') == original)

report = {'technical_checks_passed': len(checks), 'checks': checks, 'boundary_replays': replay,
          'price_candidate_records': len(rows), 'nonnull_price_fields': sum(r['unit_price_raw'] is not None for r in rows),
          'originals_rehashed': len(manifest['source_originals']), 'registry_hash_lookup_files': len(registry),
          'native_original_rows_reopened': sum(r['text_kind'] == 'original_saved_excel_cells' for r in rows),
          'approved_gold_labels': 0, 'real_request_count': 0,
          'retrieval_recall_at_5': None, 'business_price_accuracy': None,
          'not_measured_reason': 'No independent labels or production matcher; source preservation/rule replay are not business accuracy.',
          'gate_status': 'T04 technical candidate baseline passed; independent labeling and sealed business acceptance pending',
          'evaluated_candidate_sha256': splits['candidate_sha256'],
          'protected_input_hashes': manifest['inputs']}
(ROOT / 'eval/candidates/verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
print(json.dumps({k: v for k, v in report.items() if k not in ['checks', 'boundary_replays', 'protected_input_hashes', 'evaluated_candidate_sha256']}, ensure_ascii=False))
