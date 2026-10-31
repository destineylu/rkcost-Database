"""Build T04 local evaluation candidates. Never creates approved gold or prices."""
import csv
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
sys.path.insert(0, str(ROOT / 'scripts/domain'))
from contract_reference import normalize_unit

VERSION = 'T04-candidate-v1'
NEW_BOOKS = {'F2216': ('506', 'restoration', 'demolition'),
             'F2217': ('506', 'restoration', 'electrical'),
             'F2218': ('506', 'restoration', 'decoration'),
             'F2219': ('506', 'restoration', 'hvac'),
             'F2221': ('513-518', 'alteration', 'demolition'),
             'F2222': ('513-518', 'alteration', 'electrical'),
             'F2223': ('513-518', 'alteration', 'decoration'),
             'F2224': ('513-518', 'alteration', 'hvac')}
INPUTS = ['docs/plans/evidence/inventory.json', 'data/gold/restoration/price-facts.json',
          'data/gold/framework-086/price-facts.json',
          'data/gold/framework-086/supplement-02/scope-candidates.json',
          'data/domain/source-walkthroughs.json', 'data/domain/boundary-cases.json',
          'docs/domain/units.yaml', 'docs/domain/matching-rules.yaml',
          'data/gold/framework-086/supplement-03/row-review.json']

def read(p):
    return json.loads((ROOT / p).read_text(encoding='utf8'))

def sha(p):
    return hashlib.sha256((ROOT / p).read_bytes()).hexdigest()

def reviewed(value):
    if isinstance(value, dict):
        if any(value.get(k) for k in ['business_approved', 'reviewer', 'reviewer_1', 'reviewer_2',
                                      'label_1', 'label_2', 'arbitrator', 'decision', 'approved_at', 'sealed_at']):
            return True
        if value.get('seal_status') == 'sealed':
            return True
        return any(reviewed(v) for v in value.values())
    return isinstance(value, list) and any(reviewed(v) for v in value)

def write(p, value):
    target = ROOT / p
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and reviewed(read(p)):
        raise ValueError('Human review exists; create a new version: ' + p)
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf8')

def write_review(p, rows):
    target = ROOT / p
    if target.exists():
        with target.open(encoding='utf-8-sig', newline='') as f:
            if any(any(r.get(k) for k in ['reviewer_1', 'reviewer_2', 'label_1', 'label_2',
                                         'arbitrator', 'decision', 'approved_at']) for r in csv.DictReader(f)):
                raise ValueError('Human labels exist; create a new version: ' + p)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)

def raw(v):
    return None if v is None else str(v)

def main():
    # Check the entire output bundle before any mutation, including CSV labels.
    for existing in (ROOT / 'eval/candidates').glob('*.json') if (ROOT / 'eval/candidates').exists() else []:
        if reviewed(json.loads(existing.read_text(encoding='utf8'))):
            raise ValueError('Human review exists; create a new version: ' + str(existing))
    labels = ROOT / 'eval/candidates/independent-review.csv'
    if labels.exists():
        with labels.open(encoding='utf-8-sig', newline='') as f:
            if any(any(r.get(k) for k in ['reviewer_1', 'reviewer_2', 'label_1', 'label_2',
                                         'arbitrator', 'decision', 'approved_at']) for r in csv.DictReader(f)):
                raise ValueError('Human labels exist; create a new version')
    if (ROOT / 'eval/splits.json').exists() and reviewed(read('eval/splits.json')):
        raise ValueError('Reviewed split exists; create a new version')
    registry = read(INPUTS[0]); sources = {s['id']: s for s in registry}
    latest_scope = {r['code']: r for r in read(INPUTS[8])}
    all_rows = []
    for cluster, path in [('A9-restoration', INPUTS[1]), ('framework-086', INPUTS[2])]:
        for fact in read(path):
            summary = cluster == 'framework-086'
            scope = latest_scope[fact['code']] if summary else {}
            all_rows.append({
                'id': fact['fact_id'], 'cluster_id': cluster, 'zone': 'A9' if not summary else 'ABC-framework',
                'business_category_candidate': 'repair' if summary else 'restoration',
                'name': scope.get('name_summary_candidate') if summary else fact['name_raw'],
                'specification': scope.get('specification_summary_candidate') if summary else (None if fact['specification_raw'] == '' else fact['specification_raw']),
                'empty_specification_note': 'Earlier snapshot empty string is represented as null; original workbook comparison required.' if not summary and fact['specification_raw'] == '' else None,
                'text_kind': 'visual_summary_not_verbatim' if summary else 'original_saved_excel_cells',
                'unit_raw': fact['unit_raw'], 'unit_normalized': normalize_unit(fact['unit_raw']),
                'quantity_raw': None if summary else fact['quantity_raw'],
                'unit_price_raw': fact['unit_price_raw'], 'amount_raw': fact.get('amount_raw'),
                'stage': fact['stage'], 'evidence': fact['evidence'],
                'source_path': sources[fact['source_id']]['path'], 'input_snapshot': path,
                'description_snapshot': INPUTS[8] if summary else path,
                'selected_visual_observation_unapproved': scope.get('selected_visual_observation') if summary else None,
                'row_image': scope['versions']['F3529']['row_image'] if summary else None,
                'business_approved': False, 'publishable': False,
                'price_use_status': 'pending_original_scope_and_authority_review',
                'blocking_issue_ids': [], 'source_fact': fact})
    controls = []; arithmetic = []
    for fid, (zone, category, profession) in NEW_BOOKS.items():
        source = sources[fid]
        book = openpyxl.load_workbook(ROOT / source['path'], read_only=True, data_only=True)
        formula_book = openpyxl.load_workbook(ROOT / source['path'], read_only=True, data_only=False)
        sheet = next(s for s in book if s.title.startswith('4.7'))
        formula_sheet = formula_book[sheet.title]
        subtotal = Decimal('0'); count = 0
        for cells in sheet:
            values = [c.value for c in cells]
            if len(values) < 8 or not str(values[1] or '').isdigit():
                continue
            n = cells[0].row; count += 1
            issues = []
            if fid in ['F2216', 'F2221'] and n == 8: issues.append('T04-Q01')
            if values[6] is None: issues.append('T04-Q02')
            if normalize_unit(values[4]) is None: issues.append('T04-Q03')
            if '1000m以内' in str(values[3]) or '功率78kw' in str(values[3]):
                issues.append('T04-Q04')
            fact = {'id': f'{fid}-BOQ-r{n}', 'cluster_id': 'A5-mixed-contract', 'zone': zone,
                    'business_category_candidate': category, 'profession_candidate': profession,
                    'name': values[2], 'specification': values[3], 'text_kind': 'original_saved_excel_cells',
                    'code_raw': raw(values[1]), 'unit_raw': values[4],
                    'unit_normalized': normalize_unit(values[4]), 'quantity_raw': raw(values[5]),
                    'unit_price_raw': raw(values[6]), 'amount_raw': raw(values[7]),
                    'stage': 'contract_attachment_candidate',
                    'evidence': {'source_id': fid, 'sha256': source['sha256'],
                                 'locator': f"'{sheet.title}'!B{n}:H{n}"},
                    'worksheet': sheet.title, 'row': n, 'source_path': source['path'],
                    'raw_cells': {c.coordinate: {'cached_value': c.value,
                                   'formula': formula_sheet[c.coordinate].value if formula_sheet[c.coordinate].data_type == 'f' else None,
                                   'number_format': c.number_format} for c in cells[:8]},
                    'business_approved': False, 'publishable': False,
                    'price_use_status': 'pending_original_scope_and_authority_review',
                    'blocking_issue_ids': issues}
            all_rows.append(fact)
            if values[7] is not None: subtotal += Decimal(str(values[7]))
            if all(values[i] is not None for i in [5, 6, 7]):
                product = Decimal(str(values[5])) * Decimal(str(values[6]))
                arithmetic.append({'id': fact['id'], 'product_exact': str(product),
                                   'saved_amount': raw(values[7]),
                                   'difference_amount_minus_product': str(Decimal(str(values[7])) - product),
                                   'meaning': 'diagnostic_only; rounding rule not approved; never replace saved amount'})
        # Source report totals, not recalculated workbook formulas.
        saved_subtotals = [{'cell': c.coordinate, 'value': raw(sheet.cell(c.row, 8).value)}
                           for line in sheet for c in line[:3]
                           if c.value == '分部小计']
        controls.append({'source_id': fid, 'zone': zone, 'rows': count,
                         'sum_saved_line_amounts': str(subtotal), 'saved_subtotals': saved_subtotals})
        book.close(); formula_book.close()
    write('eval/candidates/price-records.json', all_rows)
    write('eval/candidates/a5-arithmetic.json', arithmetic)
    write('eval/candidates/a5-controls.json', controls)
    write('eval/candidates/a5-project.json', {
        'cluster_id': 'A5-mixed-contract', 'business_approved': False, 'publishable': False,
        'source_id': 'F2214', 'source_path': sources['F2214']['path'],
        'source_sha256': sources['F2214']['sha256'],
        'contractor_candidate': {'value': '北京中泰恒通建筑工程有限公司', 'locator': 'DOCX B17'},
        'zones': [{'zone': '506', 'category_candidate': 'restoration', 'area_approx_m2': '282', 'locator': 'DOCX B29,B31–37'},
                  {'zone': '513-518', 'category_candidate': 'alteration', 'area_approx_m2': '1366', 'locator': 'DOCX B29,B38–43'}],
        'area_total_approx_m2': {'value': '1648', 'locator': 'DOCX B29'},
        'planned_dates': {'start': '2023-01-09', 'end': '2023-03-15', 'days_raw': '65',
                          'locator': 'DOCX B45–47', 'actual_completion_not_confirmed': True},
        'amounts': {'gross': '654028.43', 'net': '600026.08', 'tax': '54002.35', 'locator': 'DOCX B53–55'},
        'pricing_mode_candidate': {'value': 'fixed_total_with_fixed_component_prices', 'locator': 'DOCX B57,B59'},
        'change_rules': {'value': 'existing price; similar price agreed; new price approved; no measures on changes', 'locator': 'DOCX B69–75'},
        'overall_book': {'source_id': 'F2225', 'source_sha256': sources['F2225']['sha256'],
                         'main_sheet': '4.4 工程项目报价汇总表',
                         'cells': {'C6': '547984.46', 'C7': '417100.82', 'C8': '130883.64',
                                   'C9': '52041.62', 'C11': '6355.8', 'C12': '8054.97',
                                   'C18': '54002.35', 'C24': '654028.43', 'G6': '41047.4'},
                         'inclusion_note': 'C11/C12 and G6 are included components; not extra additions; 4.10 blank is unknown, not confirmed zero'},
        'authority_status': 'DOCX body and saved BOQ values only; signed final version and graphics not reconciled',
        'not_allowed': ['whole contract classified as restoration', 'zone areas used as demolition BOQ quantity',
                        'same contract zones counted as independent projects', 'contract date treated as actual work date']})

    index = {r['id']: r for r in all_rows}
    queries = []
    walkthroughs = read(INPUTS[4])
    for s in walkthroughs:
        rid = s['source_fact_id']
        if rid not in index and s['evidence']['source_id'] == 'F3529':
            rid = 'F3529-' + rid
        target = index[rid]
        queries.append({'id': f'T04-R{len(queries)+1:02}', 'cluster_id': target['cluster_id'],
                        'basis': 'source_derived_description_not_real_submitted_request',
                        'demand_text': s['source_name'] + '\n' + (s['source_specification'] or ''),
                        'unit_raw': s['source_unit_raw'], 'source_text_kind': target['text_kind'],
                        'proposed_relevant_ids': [target['id']], 'evidence': target['evidence'],
                        'confirmation_focus': s['confirmation_focus'],
                        'expected_price_readiness': 'source_pending_review',
                        'label_status': 'engineering_draft_not_independent_gold',
                        'reviewer_1': None, 'reviewer_2': None, 'business_approved': False})
    new_targets = ['F2217-BOQ-r10', 'F2218-BOQ-r8', 'F2218-BOQ-r12', 'F2218-BOQ-r13',
                   'F2219-BOQ-r18', 'F2219-BOQ-r25', 'F2221-BOQ-r9', 'F2222-BOQ-r13',
                   'F2223-BOQ-r13', 'F2224-BOQ-r11']
    for rid in new_targets:
        target = index[rid]
        queries.append({'id': f'T04-R{len(queries)+1:02}', 'cluster_id': target['cluster_id'],
                        'basis': 'source_derived_description_not_real_submitted_request',
                        'demand_text': target['name'] + '\n' + (target['specification'] or ''),
                        'unit_raw': target['unit_raw'], 'source_text_kind': target['text_kind'],
                        'business_category_candidate': target['business_category_candidate'],
                        'proposed_relevant_ids': [rid], 'evidence': target['evidence'],
                        'confirmation_focus': ['supply_mode', 'scope_boundary', 'authority', 'stage'],
                        'expected_price_readiness': 'source_pending_review',
                        'label_status': 'engineering_draft_not_independent_gold',
                        'reviewer_1': None, 'reviewer_2': None, 'business_approved': False})
    write('eval/candidates/queries.json', queries)
    boundaries = [b for b in read(INPUTS[5]) if b['kind'] in ['compatibility', 'quantity']
                  and isinstance(b['expected'], str) and (b['expected'] == 'reject'
                  or b['expected'] == 'needs_information' or b['expected'].startswith(('reject_', 'needs_')))]
    refusal = [{'id': f'T04-B{i:02}', 'source_boundary_id': b['id'], 'name': b['name'],
                'kind': b['kind'], 'input': b['input'], 'expected': b['expected'],
                'basis': 'synthetic_rule_fixture_not_real_work_order',
                'rule_source': 'docs/domain/matching-rules.yaml',
                'business_approved': False, 'label_status': 'engineering_rule_fixture'}
               for i, b in enumerate(boundaries, 1)]
    write('eval/candidates/refusal-cases.json', refusal)

    comparisons = [
        ('F2145-BOQ-r8', 'F2218-BOQ-r8', 'review_features_before_comparison', '同系列17mm矿棉板只是可比候选；计量、供材和权威性仍待核'),
        ('F2218-BOQ-r8', 'F2223-BOQ-r8', 'same_cluster_not_independent', '同一合同两个区域，不能扩大独立样本量'),
        ('F2218-BOQ-r12', 'F2223-BOQ-r12', 'same_cluster_not_independent', '同合同窗台单价431.69/431.64不同，不归并或求平均掩盖差异'),
        ('F2145-BOQ-r12', 'F2218-BOQ-r12', 'reject_scope_mismatch', 'A5另含拆内衬、岩棉与封堵，不能仅按窗台铝板修复名称套A9涂饰价'),
        ('F2218-BOQ-r13', 'F2223-BOQ-r13', 'reject_dimension_mismatch', '1500×2100与1800×2100不同'),
        ('F2216-BOQ-r8', 'F2221-BOQ-r8', 'block_scope_conflict', '原文同时罗列地面并排除地面，须范围决议'),
        ('F2216-BOQ-r9', 'F2221-BOQ-r9', 'reject_scope_mismatch', '北翼明确排除暖通水管和机房拆除，同价不代表范围相同'),
        ('F3529-3.50', 'F3529-3.49', 'reject_dimension_mismatch', 'PP-R DN20和DN25不同'),
        ('F3529-2.17', 'F3529-2.18', 'reject_dimension_mismatch', '钢管DN15与DN20同价仍不能混用'),
        ('F3529-3.185', 'F3529-3.186', 'block_unresolved_boundary', '10m档位重叠须确认规则'),
        ('F2219-BOQ-r25', 'F3529-3.173', 'reject_scope_mismatch', 'B1与厚度/外径计量条件，不等同按DN范围的框架保温摘要')]
    pairs = [{'id': f'T04-P{i:02}', 'left': a, 'right': b, 'proposed_outcome': outcome,
              'reason': reason, 'evidence': [index[a]['evidence'], index[b]['evidence']],
              'label_status': 'engineering_draft_requires_independent_business_labels',
              'business_approved': False} for i, (a, b, outcome, reason) in enumerate(comparisons, 1)]
    write('eval/candidates/comparison-pairs.json', pairs)

    selected_ids = {r['evidence']['source_id'] for r in all_rows}
    selected_ids.update(['F2140', 'F2047', 'F2214', 'F2215', 'F2220', 'F2225'])
    alias_rows = []
    for fid in sorted(selected_ids):
        source = sources[fid]
        aliases = [{'id': s['id'], 'path': s['path']} for s in registry if s['sha256'] == source['sha256']]
        alias_rows.append({'source_id': fid, 'sha256': source['sha256'], 'source_path': source['path'],
                           'same_hash_registry_occurrences': aliases,
                           'scope': 'full_registry_hash_lookup; current selected originals separately rehashed'})
    write('eval/candidates/duplicate-register.json', alias_rows)
    splits = {'version': VERSION, 'unit_of_split': 'contract_cluster_not_row_or_zone',
              'grouping_authority': 'document_content_candidate; business identity not yet approved',
              'development_cluster_ids': ['A9-restoration', 'framework-086'],
              'acceptance_candidate_cluster_ids': ['A5-mixed-contract'],
              'blind_holdout': False, 'seal_status': 'not_sealed_not_business_gold',
              'construction_exposure': 'A5 contents read during dataset design; cannot report untouched holdout accuracy',
              'future_sealing': 'independent labels and corpus/query snapshots frozen before T13 tuning; new unseen cluster required for blind generalization',
              'relatedness_limit': 'all three clusters in same building group; does not prove cross-building generalization',
              'cluster_members': {c: [r['id'] for r in all_rows if r['cluster_id'] == c]
                                  for c in ['A9-restoration', 'framework-086', 'A5-mixed-contract']},
              'query_members': {c: [r['id'] for r in queries if r['cluster_id'] == c]
                                for c in ['A9-restoration', 'framework-086', 'A5-mixed-contract']},
              'candidate_paths': ['eval/candidates/price-records.json', 'eval/candidates/queries.json'],
              'candidate_sha256': {p: sha(p) for p in ['eval/candidates/price-records.json', 'eval/candidates/queries.json']}}
    write('eval/splits.json', splits)
    review = [{'item_id': r['id'], 'item_type': kind, 'cluster_id': r.get('cluster_id', ''),
               'reviewer_1': '', 'label_1': '', 'reviewer_2': '', 'label_2': '',
               'disagreement': '', 'arbitrator': '', 'decision': '', 'approved_at': '',
               'instruction': '分别独立核对原文；分歧仲裁；标签通过不等于合同授权或价格发布'}
              for kind, items in [('price', all_rows), ('retrieval', queries), ('comparison', pairs), ('boundary', refusal)]
              for r in items]
    write_review('eval/candidates/independent-review.csv', review)
    write('eval/candidates/build-manifest.json', {
        'version': VERSION, 'business_approved': False, 'publishable': False,
        'record_count': len(all_rows), 'nonnull_price_fields': sum(r['unit_price_raw'] is not None for r in all_rows),
        'unknown_price_fields': [r['id'] for r in all_rows if r['unit_price_raw'] is None],
        'counts_by_cluster': dict(Counter(r['cluster_id'] for r in all_rows)),
        'counts_by_zone_A5': dict(Counter(r['zone'] for r in all_rows if r['cluster_id'] == 'A5-mixed-contract')),
        'query_count': len(queries), 'refusal_count': len(refusal), 'comparison_count': len(pairs),
        'approved_price_count': 0, 'real_submitted_request_count': 0,
        'inputs': {p: sha(p) for p in INPUTS},
        'source_originals': {fid: sources[fid] for fid in sorted(selected_ids)},
        'reading_scope_A5': 'F2214 saved DOCX body; eight 4.7 BOQ name/spec/unit/quantity/price/amount fields; F2215/F2220 zone totals; F2225 totals. Other sheets/graphics/signatures not fully reconciled.',
        'downstream_gate': 'model/interfaces/review UI may proceed; approved numeric references and settlement disabled'})
    write('eval/candidates/reading-log.json', {
        'scope': 'additional focused reading; does not overwrite earlier all-library coverage claims',
        'records': [{'source_id': fid, 'sha256': sources[fid]['sha256'],
                     'source_path': sources[fid]['path'],
                     'reading_status': 'saved_BOQ_main_name_spec_unit_quantity_price_amount_read',
                     'not_claimed': 'material/resource/analysis sheets fully reconciled or business approved'}
                    for fid in NEW_BOOKS] +
                   [{'source_id': fid, 'sha256': sources[fid]['sha256'], 'source_path': sources[fid]['path'],
                     'reading_status': status, 'not_claimed': 'graphics/signatures/final authority approved'}
                    for fid, status in [('F2214', 'saved_DOCX_body_read'),
                                        ('F2215', 'zone_summary_saved_cells_read'),
                                        ('F2220', 'zone_summary_saved_cells_read'),
                                        ('F2225', 'six_sheets_saved_control_cells_read')]],
        'business_approved': False})
    register = ['# A5补充来源登记', '', '只登记本轮追加的阅读范围；原件不改动。正文提取与图形/签章审查分开。', '',
                '| 文件 | 阅读范围 | 原件 |', '|---|---|---|']
    for record in read('eval/candidates/reading-log.json')['records']:
        register.append(f"| {record['source_id']} | {record['reading_status']} | [打开原件](<../../{record['source_path']}>) |")
    register.extend(['', '每行清单单元格定位见[价格候选](../../eval/candidates/price-records.json)；'
                     '合同/汇总事实见[A5项目候选](../../eval/candidates/a5-project.json)。'
                     '同合同两个区域不作为两个独立案例；本次没有审定/实付金额证据。', ''])
    (ROOT / 'docs/qa').mkdir(parents=True, exist_ok=True)
    (ROOT / 'docs/qa/a5-source-register.md').write_text('\n'.join(register), encoding='utf8')
    print(json.dumps({'records': len(all_rows), 'queries': len(queries), 'refusals': len(refusal),
                      'new_A5_records': sum(r['cluster_id'] == 'A5-mixed-contract' for r in all_rows)}, ensure_ascii=False))

if __name__ == '__main__':
    main()
