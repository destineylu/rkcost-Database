"""Incremental native workbook parsing; no OCR, approvals or source rewrites."""
from backend.ingestion.source_paths import local_original
import hashlib
import json
import re
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from django.db import transaction
from backend.core.models import (NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence,
                                 ExcelPriceIntake, ExcelIntegrationRun)
from scripts.ingest_native_reorganized_excel import iter_workbook, text, number, sha_file, row_building

VERSION = 'INTEGRATION_V8_EXPLICIT_SERVICE_PRICE_HEADERS_1'
ROLES = {
    'name': ('清单项目名称', '项目名称', '子目名称', '工程内容', '项目内容', '施工内容', '列项内容',
             '采购清单', '设备名称', '材料名称', '产品名称', '分项名称', '名称', '项目', '工作内容',
             '项目描述', '清单', '维修项目', '项目名称与特征', '产品或部件名称', '货物名称', '品牌系列',
             '标识名称','品名','设备','样品名称','功能内容','服务内容','维护保养项目','维保项目','维保工作外包内容','维保工作内容','地板材质','配件名称','时段','位置/数量/规格','description', 'itemdescription', 'itemname', 'item'),
    'unit': ('计量单位', '单位', 'unit'),
    'qty': ('工程量', '数量', '工程数量', '计价数量', 'qty', 'quantity'),
    'rate': ('综合单价', '单价', '除税单价', '不含税单价', '含税单价', '投标单价', '报价单价',
             '含税综合单价','不含税综合单价','分项单价','合计单价','材料单价','不含税价','含税价',
             '一年维保单价','年度维保价格','维保报价','费用/年','单次、单个费用','合同中单价','本次单价','含税价格',
             '检测单价','药剂/配件单价','维修/换新单价','原地板拆除单价','拆除地板运输单价','安装单价','unitprice', 'unitrate'),
    'amount': ('合价', '综合合价', '总价', '金额', '合计金额', '合计', '含税总价', '含税合价', '不含税合价', '除税合价', 'amount'),
    'spec': ('项目特征描述', '项目特征', '规格型号', '规格型号、参数', '规格参数','规格及型号','面料成份','材质工艺','规格', '型号', '技术要求', '费用构成说明/做法说明'),
    'seq': ('序号', '项次'), 'code': ('项目编码', '清单编码', '定额编号'),
}
BLOCK = ('汇总', '分析', '组成', '构成', '费率', '封面', '扉页', '税金', '总价措施', '计算式', '计算表', '人材机')
NONITEM = re.compile(r'总计|合计|小计|汇总|总价|总额|总金额|税金|税额|规费|subtotal|^total$|整个项目|分部小计', re.I)


def norm(value):
    return re.sub(r'[\s（）()：:，,]', '', text(value)).lower()


def merged_header_ranges(path):
    """Physical merge geometry, never a guess based on adjacent text."""
    from backend.ingestion.storage import detect_format
    actual=detect_format(path)
    if actual=='.xls':
        from scripts.ingest_native_reorganized_excel import xlrd
        book=xlrd.open_workbook(str(path),formatting_info=True,on_demand=True)
        try:return {sheet.name:list(sheet.merged_cells) for sheet in book.sheets()}
        finally:book.release_resources()
    from backend.ingestion.parsers.package import Package
    from openpyxl.utils.cell import range_boundaries
    ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
    rel='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
    with path.open('rb') as stream:
        package=Package(stream)
        try:
            workbook=package.xml('xl/workbook.xml');relations=package.relationships('xl/workbook.xml');result={}
            for sheet in workbook.findall('.//'+ns+'sheet'):
                part=package.target('xl/workbook.xml',relations[sheet.get(rel)])
                ranges=[]
                for merge in package.xml(part).findall('.//'+ns+'mergeCell'):
                    c1,r1,c2,r2=range_boundaries(merge.get('ref'));ranges.append((r1-1,r2,c1-1,c2))
                result[sheet.get('name')]=ranges
            return result
        finally:package.close()


def source_name(values,column,headings,merges):
    raw=values[column] if column<len(values) else ''
    if not re.fullmatch(r'\d+(?:\.\d+)*\.?',raw):return raw,column,None
    for r1,r2,c1,c2 in merges:
        if c1!=column or c2-c1<2 or not any(r1<=rid-1<r2 for rid,_ in headings):continue
        options=[i for i in range(c1+1,min(c2,len(values))) if values[i] and number(values[i]) is None]
        if len(options)==1:
            i=options[0];return values[i],i,{'range_zero_based':[r1,r2,c1,c2],'original_sequence':raw,'header_column':column+1,'actual_name_column':i+1}
    return '',column,None  # A sequence number alone is never the engineering name.


def role_columns(values):
    result = {}
    for role, names in ROLES.items():
        scores = []
        for i, raw in enumerate(values):
            val = norm(re.sub(r'[（(][^）)]*[）)]', '', text(raw)))
            if not val or len(val) > 45:
                continue
            for priority,alias in enumerate(names):
                key = norm(alias)
                tail = val[len(key):] if val.startswith(key) else None
                if val == key or (tail is not None and re.fullmatch(r'[元/㎡m²³23次台套个项件桶吨樘年日小时kg%含税不含税暂定]*', tail)):
                    scores.append((100 if val == key else 80, len(key), i, priority))
                    break
        if scores:
            if role=='name':
                best=min(scores,key=lambda x:(-x[0],-x[1],x[3],x[2]))
                result[role]=[best[2]];continue
            top = max(s[:2] for s in scores)
            found = sorted({s[2] for s in scores if s[:2] == top or role in ('rate', 'qty', 'amount')})
            result[role] = found
    return result


def price_heading(headings, column, merges):
    labels=[]
    for rid, cells in headings:
        value=cells[column] if column<len(cells) else ''
        if not value:
            for r1,r2,c1,c2 in merges:
                if r1<=rid-1<r2 and c1<=column<c2 and c1<len(cells):
                    value=cells[c1];break
        if value and value not in labels:labels.append(value)
    return ' / '.join(labels)[:500]


def review_roles(values, source=None):
    roles=role_columns(values)
    if source is None:return roles
    # Reviewed exceptions are tied to immutable content and exact original labels.
    profiles={
        'ab69af6cb6d8b40346a10340fd776d48c28b466e2a34bf6df8ffcfd806733c4d':{'name':('楼座',),'qty':('面积m²',),'amount':('维保金额',)},
        '1baa6d453f2ac068b33e9455dcd7f668fab6249e93adcbf86fbcd7efa8042354':{'unit':('单位',),'rate':('单位元',)},
        '3ef92e703270015751d24b681884ffe34b6c7a80622bf8b9955dba37c220caf8':{'name':('位置',)},
        '51e6b379977c68842a296c54c31bf5be1a1b1840f0ba1e37e59cbb85880d90cb':{'name':('gua',)},
        'f3598058493af70eca6b7fee8c15c37761ca1eda86bb4df8f67d040a5bd9d240':{'rate':('台/年',),'qty':('锅炉数量',),'amount':('合计费用元',)},
    }
    for role,labels in profiles.get(getattr(source,'source_sha256',''),{}).items():
        matched=[i for i,v in enumerate(values) if norm(v) in labels]
        if matched:roles[role]=matched
    return roles


def headers(window, review_source=None):
    """Overlay roles across up to three adjacent rows, never infer numeric columns."""
    merged = {}
    for _, values in window:
        for key, columns in review_roles(values,review_source).items():
            merged[key] = columns
    required = ('name', 'rate')
    if not all(k in merged for k in required):
        return None
    # Explicit name + explicit rate is valid *incomplete evidence*, never a fabricated unit.
    if 'unit' in merged and len(merged['unit']) != 1 and review_source is None:
        return None
    if any(len(merged[k]) != 1 for k in required if k != 'rate'):
        return None
    # Multiple suppliers, rounds or tax bases remain independent price evidence.
    if len(merged['rate']) > 1 or len(merged.get('qty', [])) > 1 or len(merged.get('amount', [])) > 1 or len(merged.get('unit',[]))>1:
        return {'ambiguous': merged}
    out = {k: v[0] for k, v in merged.items() if len(v) == 1}
    if len({out[k] for k in required}) != len(required):
        return None
    if len({out[k] for k in ('name', 'unit', 'qty', 'rate', 'amount') if k in out}) != len([k for k in ('name', 'unit', 'qty', 'rate', 'amount') if k in out]):
        return None
    return out


def parse_workbook(path, source, *,allow_summary_unit_rates=False,force_review_evidence=False):
    complete, partial, sheets = [], [], []
    merges=merged_header_ranges(path) if force_review_evidence else {}
    for sheet, stream, error in iter_workbook(path):
        report = {'worksheet': sheet, 'rows_read': 0, 'headers': [], 'header_observations': [], 'issues': Counter(), 'complete': 0, 'partial': 0}
        sheets.append(report)
        if error or stream is None:
            report['issues']['READ_ERROR'] += 1
            report['error'] = error
            continue
        window, active, segment = [], None, []
        building = source.building_hint if source.building_hint in ('A座', 'B座', 'C座') else 'UNKNOWN'
        context = {'floor': '', 'area': '', 'supplier_candidate': '', 'tax_basis': ''}
        blocked = any(k in sheet.lower() for k in BLOCK if not (allow_summary_unit_rates and k=='汇总'))

        def flush():
            if not segment:
                return
            good = sum(r.get('amount_check') == 'MONEY_MATCH' for r in segment)
            full = [r for r in segment if r['kind'] == 'complete']
            valid = not full or (good >= 1 and good / len(full) >= .8)
            for record in segment:
                kind = record.pop('kind')
                if kind == 'complete' and (not valid or force_review_evidence):
                    report['issues']['UNVALIDATED_NUMERIC_SEGMENT'] += 1
                    raw_unit = record['unit']
                    if force_review_evidence:
                        record['source_columns']['technical_arithmetic']={'check':record.get('amount_check'),
                            'recomputed_amount':record.get('recomputed_amount'),'rule':'quantity × rate; Decimal HALF_UP 0.01; annual frequency or adjustment not inferred'}
                    record = {k: v for k, v in record.items() if k not in ('original_sequence', 'table_header_row',
                        'recomputed_amount', 'price_stage_candidate', 'unit')}
                    record.update(unit_raw=raw_unit, evidence_kind='EXPLICIT_RATE_CONTEXT_REVIEW' if force_review_evidence else 'UNVALIDATED_NUMERIC_PRICE_CONTEXT',
                                  rate_header='明确单价列；数量与金额关系需核实', amount_check='UNVALIDATED_NUMERIC_SEGMENT')
                    kind = 'partial'
                (complete if kind == 'complete' else partial).append(record)
                report[kind] += 1

        for rid, values in stream:
            report['rows_read'] += 1
            vals = [text(v) for v in values[:120]]
            if not any(vals):
                continue
            if blocked:
                report['issues']['NON_DETAIL_SHEET'] += 1
                continue
            b = row_building(vals)
            if b:
                building = b
            for value in vals:
                match = re.match(r'^(?:报价公司名称|投标人名称|施工单位|供应商|报价单位)[（(]?[^：:]{0,8}[）)]?[：:]\s*(.+)', value)
                if match:
                    context['supplier_candidate'] = match[1][:200]
                if re.match(r'^(?:楼层|楼层区域|区域)[：:]', value):
                    context['floor' if value.startswith('楼层') else 'area'] = value[:100]
                if ('含税' in value or '不含税' in value or '税率' in value) and len(value) < 150:
                    context['tax_basis'] = value
            roles = review_roles(vals,source if force_review_evidence else None)
            if len(roles) >= 2 and len(report['header_observations']) < 12:
                report['header_observations'].append({'row': rid, 'roles': roles,
                    'raw_cells': [[c + 1, v] for c, v in enumerate(vals) if v]})
            if roles and ('rate' in roles or len(roles)>=2 or (not active and 'name' in roles)):
                if not window or rid - window[-1][0] > 2:
                    window = []
                window = (window + [(rid, vals)])[-3:]
                found = headers(window,source if force_review_evidence else None)
                if found:
                    flush(); segment = []
                    active = {'columns': found, 'row': rid, 'headings': list(window), 'context': context.copy()}
                    report['headers'].append({'row': rid, 'columns': found})
                    continue
            if not active:
                continue
            columns = active['columns']
            if 'ambiguous' in columns:
                groups = columns['ambiguous']
                def value_at(col):
                    return vals[col] if col < len(vals) else ''
                name,name_column,name_merge=source_name(vals,groups['name'][0],active['headings'],merges.get(sheet,[]))
                if not name or NONITEM.search(name) or (force_review_evidence and re.fullmatch(r'管理费|利润|优惠.*',name)):
                    continue
                for rate_col in groups['rate']:
                    unit_cols=[c for c in groups.get('unit',[]) if c<rate_col]
                    unit_col=max(unit_cols) if unit_cols else None
                    unit=value_at(unit_col) if unit_col is not None else ''
                    if unit and number(unit) is not None:unit=''
                    raw_rate = value_at(rate_col)
                    if number(raw_rate) is None:
                        continue
                    before = [c for c in groups.get('qty', []) if c < rate_col]
                    after = [c for c in groups.get('amount', []) if c > rate_col]
                    qty_col = max(before) if before else None
                    amount_col = min(after) if after else None
                    context_headers = []
                    for hr, headings in active['headings']:
                        context_headers.append([hr, [[c + 1, v] for c, v in enumerate(headings) if v]])
                    label=price_heading(active['headings'],rate_col,merges.get(sheet,[]))
                    spec=value_at(groups['spec'][0]) if groups.get('spec') else ''
                    if force_review_evidence:spec=(spec+' [价格口径候选：'+label+'；待核]')[:1500]
                    capture = dict(worksheet=sheet, source_row=rid, building=building, item_name=name[:400],
                        specification=spec, unit_raw=unit[:100], quantity_raw=value_at(qty_col)[:160] if qty_col is not None else '',
                        unit_price_raw=raw_rate[:160], amount_raw=value_at(amount_col)[:160] if amount_col is not None else '',
                        evidence_kind=f'MULTI_CONTEXT_RATE_COL_{rate_col + 1}',
                        rate_header=(f'原表第{rate_col + 1}列：{label}；口径独立待核')[:240], amount_check='MULTI_CONTEXT_REVIEW',
                        source_columns={'name': name_column + 1, 'name_header_merge':name_merge,'unit': unit_col+1 if unit_col is not None else None,
                            'rate': rate_col + 1, 'qty': qty_col + 1 if qty_col is not None else None,
                            'amount': amount_col + 1 if amount_col is not None else None,
                            'rule_version': VERSION,'force_context_review':force_review_evidence,'original_row_cells':[[c+1,v] for c,v in enumerate(vals) if v], 'context': active['context'], 'context_headers': context_headers})
                    capture['row_fingerprint'] = hashlib.sha256(json.dumps(capture, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
                    segment.append(dict(capture, kind='partial'))
                    report['issues']['MULTIPLE_PRICE_CONTEXT_REQUIRES_REVIEW'] += 1
                continue
            def cell(key):
                col = columns.get(key)
                return vals[col] if col is not None and col < len(vals) else ''
            name,name_column,name_merge=source_name(vals,columns['name'],active['headings'],merges.get(sheet,[]))
            unit=cell('unit');unit_conflict=None
            if force_review_evidence and unit and number(unit) is not None:
                unit_conflict={'raw_unit_cell':unit,'raw_quantity_cell':cell('qty'),'reason':'单位列为数值；保留原格，不猜测调换列'};unit=''
            if not name or len(name) > 400 or NONITEM.search(name) or (force_review_evidence and re.fullmatch(r'管理费|利润|优惠.*',name)) or len(unit) > 60 or (unit and number(unit) is not None) or unit in ('元', '金额'):
                continue
            q, rate, amt = number(cell('qty')), number(cell('rate')), number(cell('amount'))
            if rate is None:
                report['issues']['MISSING_OR_NONNUMERIC_RATE'] += 1
                continue
            # Adjustments can be negative, but must carry exact matching amount evidence.
            evidence = {k: c + 1 for k, c in columns.items()}
            evidence['name']=name_column+1
            if force_review_evidence:evidence.update(name_header_merge=name_merge,unit_column_conflict=unit_conflict,original_row_cells=[[c+1,v] for c,v in enumerate(vals) if v])
            evidence.update(rule_version=VERSION, context=active['context'], force_context_review=force_review_evidence, header_rows=[r for r, _ in active['headings']],
                            raw_headers=[[r, v] for r, v in active['headings']], original_item_code=cell('code'))
            shared = dict(worksheet=sheet, source_row=rid, building=building, item_name=name,
                          specification=cell('spec')[:1500], quantity_raw=cell('qty')[:160],
                          unit_price_raw=cell('rate')[:160], amount_raw=cell('amount')[:160], source_columns=evidence)
            fp = hashlib.sha256(json.dumps(shared, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            shared['row_fingerprint'] = fp
            if unit and q is not None and amt is not None and 'qty' in columns and 'amount' in columns:
                recomputed = (q * rate).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
                check = 'MONEY_MATCH' if abs(recomputed - amt) <= Decimal('.02') else 'MONEY_MISMATCH_REVIEW'
                segment.append(dict(shared, kind='complete', unit=unit, original_sequence=cell('seq')[:70],
                                    table_header_row=active['row'], recomputed_amount=str(recomputed),
                                    amount_check=check, price_stage_candidate=(source.document_stage_candidate + '_UNCONFIRMED')[:45]))
            elif not unit or 'amount' not in columns or 'qty' not in columns:
                segment.append(dict(shared, kind='partial', unit_raw=unit,
                                    evidence_kind='EXPLICIT_PRICE_MISSING_UNIT' if not unit else 'EXPLICIT_PRICE_MISSING_QTY_OR_AMOUNT',
                                    rate_header=f'原表第{columns["rate"] + 1}列；数量或合价缺失', amount_check='NOT_APPLICABLE'))
            else:
                report['issues']['INCOMPLETE_NUMERIC_FIELDS'] += 1
        flush()
    return complete, partial, sheets


def ingest_source(source, retry=False, *,allow_summary_unit_rates=False,force_review_evidence=False):
    parser_key=VERSION+('_REVIEW_CONTEXT' if allow_summary_unit_rates or force_review_evidence else '')
    run, _ = ExcelIntegrationRun.objects.get_or_create(source=source, parser_version=parser_key,
                                                      defaults={'findings': {'state': 'pending'}})
    if run.status not in ('PENDING', 'ERROR', 'RUNNING') and not retry:
        return run
    run.attempts += 1; run.status = 'RUNNING'; run.save()
    try:
        path = local_original(Path(source.original_root) / source.relative_path)
        if sha_file(path) != source.source_sha256:
            raise ValueError('SOURCE_SHA256_CHANGED')
        full, partial, sheets = parse_workbook(path, source,allow_summary_unit_rates=allow_summary_unit_rates,force_review_evidence=force_review_evidence)
        with transaction.atomic():
            # SQLite serializes the writes; recheck all physical locations inside the transaction.
            full_occupied = set(source.price_rows.values_list('worksheet', 'source_row'))
            occupied = full_occupied | set(source.partial_price_rows.values_list('worksheet', 'source_row'))
            partial_keys = set(source.partial_price_rows.values_list('worksheet', 'source_row', 'evidence_kind'))
            partial_cells = {(sh, row, cols.get('rate')) for sh, row, cols in
                             source.partial_price_rows.values_list('worksheet', 'source_row', 'source_columns')}
            legacy = set(ExcelPriceIntake.objects.filter(source_sha256=source.source_sha256).values_list('worksheet', 'original_row'))
            counts = Counter()
            for records, model in ((full, NativeExcelPriceCandidate), (partial, NativeExcelPartialPriceEvidence)):
                for row in records:
                    pos = (row['worksheet'], row['source_row'])
                    multi = model is NativeExcelPartialPriceEvidence and row['evidence_kind'].startswith('MULTI_CONTEXT')
                    duplicate = ((pos in full_occupied or (*pos, row['evidence_kind']) in partial_keys or
                                  (*pos, row['source_columns'].get('rate')) in partial_cells) if multi else pos in occupied)
                    if duplicate or pos in legacy:
                        counts['existing_source_rows'] += 1
                        continue
                    model.objects.create(source=source, **row)
                    occupied.add(pos)
                    if model is NativeExcelPartialPriceEvidence:
                        partial_keys.add((*pos, row['evidence_kind']))
                        partial_cells.add((*pos, row['source_columns'].get('rate')))
                    counts['complete' if model is NativeExcelPriceCandidate else 'partial'] += 1
            run.complete_rows += counts['complete']; run.partial_rows += counts['partial']
            issues = Counter()
            for s in sheets:
                issues.update(s['issues'])
            if issues['READ_ERROR']:
                status = 'PARTIAL_READ_ERROR_REVIEW'
            elif full or partial:
                status = 'EXTRACTED_PENDING_REVIEW'
            elif issues['MULTIPLE_PRICE_CONTEXT_REQUIRES_REVIEW']:
                status = 'MULTIPLE_PRICE_CONTEXT_REVIEW'
            elif issues['MISSING_OR_NONNUMERIC_RATE']:
                status = 'UNPRICED_OR_MISSING_RATE_REVIEW'
            elif all(not s['headers'] for s in sheets):
                status = 'NO_SAFE_DETAIL_HEADER_REVIEW'
            else:
                status = 'INCOMPLETE_OR_UNVALIDATED_REVIEW'
            run.status = status
            run.findings = {'sheets': sheets, 'issue_counts': dict(issues), 'last_inserted': dict(counts),
                            'source_verified': True, 'business_approval': False}
            run.save()
        return run
    except Exception as exc:
        run.refresh_from_db(); run.status = 'ERROR'; run.findings = {'error': str(exc), 'error_type': type(exc).__name__}; run.save()
        return run
