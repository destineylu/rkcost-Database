"""Small deterministic read-only projections for DEMO-MVP-0."""
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / 'data' / 'parsers' / 'native-row-evidence.json'
PRICE_FACTS = ROOT / 'data' / 'gold' / 'framework-086' / 'price-facts.json'
PRICE_RECORDS = ROOT / 'eval' / 'candidates' / 'price-records.json'
PDF_SIDECAR = Path(r'F:\程序\database-materials\bulk-pdf-full-run-01\demo-export.jsonl')


def _record(record_id, source_type, source_file, project, location, quantity, unit,
            unit_price, total, notes, reference, review='EXTRACTED_UNREVIEWED'):
    return {'record_id': record_id, 'candidate_id': record_id,
            'source_id': (reference or {}).get('source_id') if isinstance(reference, dict) else None,
            'source_type': source_type, 'source_file': source_file,
            'source_page': reference.get('page') if isinstance(reference, dict) else None,
            'project_name': project, 'location': location, 'quantity_literal': quantity,
            'unit_literal': unit, 'unit_price_literal': unit_price, 'total_literal': total,
            'process_notes': notes, 'applicability_notes': None, 'review_status': review,
            'data_quality': 'EXTRACTED_UNREVIEWED', 'source_reference': reference,
            'demo_only': True}


def records():
    rows = []
    try:
        excel = json.loads(PRICE_RECORDS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        excel = []
    for item in excel:
        evidence = item.get('evidence') or {}
        rows.append(_record(item.get('id'), 'EXCEL', item.get('source_path') or 'price-records.json',
                            item.get('name'), item.get('zone'), item.get('quantity_raw'),
                            item.get('unit_raw'), item.get('unit_price_raw'), item.get('amount_raw'),
                            item.get('specification'), evidence))
    try:
        facts = json.loads(PRICE_FACTS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        facts = []
    for item in facts:
        source_type = 'FRAMEWORK_ATTACHMENT' if item.get('source_id') == 'F3529' else 'PDF'
        rows.append(_record(item.get('fact_id'), source_type, item.get('source_id', 'price-facts.json'),
                            item.get('label_for_review') or 'PDF 历史价格候选', '待确认',
                            item.get('quantity_in_quote'), item.get('unit_raw'),
                            item.get('unit_price_raw'), None,
                            item.get('specification_for_review'), {'page': item.get('page'), 'source_id': item.get('source_id'),
                            'locator': (item.get('evidence') or {}).get('locator')}))
    # The full-run PDF export is a read-only line-level sidecar.  Keep its
    # rows separate from the frozen facts and preserve the common source id.
    try:
        sidecar = [json.loads(line) for line in PDF_SIDECAR.read_text(encoding='utf-8').splitlines() if line.strip()]
    except (OSError, ValueError):
        sidecar = []
    for item in sidecar:
        source_id = item.get('source_id') or item.get('source_document_id')
        rows.append(_record(
            item.get('candidate_id'), 'PDF', str(PDF_SIDECAR),
            item.get('item_description_literal') or item.get('name') or 'PDF 行级候选',
            item.get('location_literal'), item.get('quantity_literal'),
            item.get('unit_literal'), item.get('unit_price_literal'), item.get('total_literal'),
            ' '.join(str(item.get(key) or '') for key in ('model_literal', 'brand_literal')),
            {'source_id': source_id, 'page': item.get('page_number'),
             'locator': f"page {item.get('page_number')}, row {item.get('row_index')}"},
        ))
    return rows


def framework_candidate():
    return {'record_id': 'framework-demo-086', 'source_type': 'FRAMEWORK',
            'source_file': 'T18-A2 hypothesis packet', 'source_page': None,
            'project_name': 'ABC座腐蚀管道更换工程框架协议', 'location': None,
            'quantity_literal': '待工单', 'unit_literal': None, 'unit_price_literal': None,
            'total_literal': None, 'process_notes': 'HYPOTHESIS ONLY',
            'applicability_notes': '未来由结算预览沉淀', 'review_status': 'DEMO_ONLY',
            'data_quality': 'STRUCTURED_HYPOTHESIS', 'source_reference': {'agreement_key': 'RK-F-GC-2026-086'},
            'demo_only': True}


def stats(rows=None):
    rows = records() if rows is None else rows
    return {'excel': sum(r['source_type'] == 'EXCEL' for r in rows),
            'pdf': sum(r['source_type'] == 'PDF' for r in rows),
            'framework_attachment': sum(r['source_type'] == 'FRAMEWORK_ATTACHMENT' for r in rows), 'framework': 1,
            'pending': sum(r['review_status'] == 'EXTRACTED_UNREVIEWED' for r in rows),
            'complete': sum(all(r.get(key) not in (None, '') for key in ('project_name', 'quantity_literal', 'unit_literal')) for r in rows),
            'missing': sum(any(r.get(key) in (None, '') for key in ('quantity_literal', 'unit_literal')) for r in rows)}


def parse_request(text):
    text = (text or '').strip()
    matches = list(re.finditer(r'(\d+(?:\.\d+)?)\s*(㎡|m²|m2|m|米|台|个|套)?', text))
    number = next((item for item in matches if item.group(2)), matches[-1] if matches else None)
    quantity = number.group(1) if number else None
    unit = number.group(2) if number else None
    keywords = [word for word in re.findall(r'[\u4e00-\u9fffA-Za-z]{2,}', text) if word not in ('约', '装修恢复')]
    for term in ('电气配管', '吊顶拆除', '拆除吊顶'):
        if term in text and term not in keywords:
            keywords.append(term)
    keywords = [word.replace('约', '') for word in keywords if word.replace('约', '')]
    return {'raw': text, 'keywords': keywords, 'quantity': quantity, 'unit': unit,
            'location': next((word for word in keywords if '座' in word or '层' in word), None)}


def match(text):
    request = parse_request(text)
    candidates = []
    for row in records():
        haystack = ' '.join(str(row.get(key) or '') for key in ('project_name', 'process_notes', 'location', 'unit_literal', 'source_file'))
        description = str(row.get('project_name') or '') + ' ' + str(row.get('process_notes') or '')
        # Keep a named work item scoped to records that actually describe it;
        # this prevents broad numeric/unit tokens from pulling unrelated rows.
        named = [word for word in request['keywords'] if len(word) >= 3 and not word.isdigit()]
        if named and any(word in request['raw'] for word in ('电气配管', '吊顶拆除', '拆除吊顶')):
            equivalent = any(word in haystack for word in named)
            if '拆除吊顶' in request['raw'] or '吊顶拆除' in request['raw']:
                equivalent = '拆除' in haystack and '吊顶' in haystack
            if not equivalent:
                continue
        hits = [word for word in request['keywords'] if word in haystack]
        if ('拆除吊顶' in request['raw'] or '吊顶拆除' in request['raw']) and '吊顶' in description and '拆除' in description:
            hits = list(dict.fromkeys(hits + ['拆除', '吊顶']))
        if '电气配管' in request['raw'] and '电气配管' in str(row.get('project_name') or ''):
            hits = list(dict.fromkeys(hits + ['电气配管']))
        reasons = []
        if hits: reasons.append('项目关键词相同：' + '、'.join(hits))
        if request['unit'] and row['unit_literal'] and request['unit'].casefold() in str(row['unit_literal']).casefold():
            reasons.append('单位一致')
        if request['unit'] and row['unit_literal'] and request['unit'] not in str(row['unit_literal']):
            reasons.append('单位待核对')
        if not reasons: continue
        level = 'HIGH' if len(reasons) > 1 else 'MEDIUM'
        candidates.append({**row, 'match_level': level, 'match_reasons': reasons,
                           'differences': ['历史记录尚未全部人工审核', '价格口径待确认'],
                           'source_locator': row.get('source_reference')})
    return {'request': request, 'candidates': candidates[:12],
            'interval': price_interval(candidates),
            'notice': '以下价格来自尚未全部人工审核的历史候选数据，仅用于功能演示。'}


def price_interval(candidates):
    candidates = [row for row in candidates if row.get('source_type') != 'FRAMEWORK_ATTACHMENT']
    values = []
    for row in candidates:
        try: values.append(Decimal(str(row.get('unit_price_literal'))))
        except (InvalidOperation, TypeError, ValueError): pass
    priced = [row for row in candidates if row.get('unit_price_literal') not in (None, '')]
    source_ids = {row.get('source_id') for row in priced if row.get('source_id')}
    if len(values) < 2 or len(source_ids) < 2 or len({row.get('unit_literal') for row in priced}) != 1:
        return {'available': False, 'message': '当前没有足够结构化的历史价格形成候选区间。'}
    values.sort()
    middle = len(values) // 2
    median = values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / Decimal('2')
    return {'available': True, 'min': str(values[0]), 'max': str(values[-1]),
            'median': format(median, 'f'), 'count': len(values), 'source_count': len(source_ids)}
