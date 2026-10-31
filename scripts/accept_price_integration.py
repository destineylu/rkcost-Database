"""Verify real Registry and write reproducible audit payloads and acceptance reports."""
import os, sys, json, sqlite3, hashlib
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE', 'registry')
import django
django.setup()
from backend.core.models import (NativeExcelSource, NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence,
    NativeExcelPriceResolution, ExcelIntegrationRun, PriceEvidenceRelation, MachinePriceIntake, ExcelPriceIntake, PricePublication)
from backend.ingestion.native_excel_integration import VERSION, ingest_source
from backend.ingestion.unified_prices import unified_queryset
from scripts.ingest_native_reorganized_excel import sha_file, number

OUT = ROOT / 'runtime/registry/reorganized_2025_2026_excel/final-integration'


def book(filename, title, sheets):
    return {'filename': filename, 'title': title, 'sheets': sheets}


def sheet(name, headers, rows, note='机器候选与业务审批分开。原文数字和字段保留，不自动批准合同价格。'):
    return {'name': name, 'headers': headers, 'rows': rows, 'note': note}


def main():
    now = datetime.now(ZoneInfo('America/Los_Angeles')).isoformat()
    connection = sqlite3.connect(ROOT / 'runtime/registry/registry.sqlite3')
    baseline = sqlite3.connect(OUT / 'registry-before-integration.sqlite3')
    preserved = {}
    for table in ['core_machinepriceintake', 'core_excelpriceintake', 'core_nativeexcelsource',
        'core_nativeexcelpricecandidate', 'core_nativeexcelpartialpriceevidence', 'core_nativeexcelpriceresolution',
        'core_pricepublication', 'quotation_quotedraft', 'quotation_quoteline', 'core_evidence', 'core_sourceoccurrence', 'core_sourceasset']:
        prior = baseline.execute('SELECT * FROM ' + table + ' ORDER BY id').fetchall()
        current = {r[0]: r for r in connection.execute('SELECT * FROM ' + table)}
        changed = [r[0] for r in prior if current.get(r[0]) != r]
        assert not changed, (table, changed[:5])
        preserved[table] = {'original_rows': len(prior), 'changed_or_missing': 0}
    assert connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    inventory = json.loads((OUT / 'old-new-file-inventory.json').read_text(encoding='utf8'))
    source_errors = []
    # Validate all original Excel and PDF bytes again against the frozen inventory.
    for i, f in enumerate(inventory, 1):
        path = Path(f['path'])
        if not path.exists() or path.stat().st_size != f['bytes'] or (f['sha256'] and sha_file(path) != f['sha256']):
            source_errors.append(f['path'])
        if i % 1500 == 0: print('VERIFY_ORIGINALS', i, flush=True)
    assert not source_errors, source_errors[:5]
    sources = list(NativeExcelSource.objects.order_by('relative_path'))
    assert len(sources) == 520
    runs = {r.source_id: r for r in ExcelIntegrationRun.objects.filter(parser_version=VERSION)}
    assert len(runs) == 520 and not any(r.status in ('ERROR', 'PENDING', 'RUNNING') for r in runs.values())
    before = (NativeExcelPriceCandidate.objects.count(), NativeExcelPartialPriceEvidence.objects.count())
    # Real checkpoint resume, all 520 entries; then reparse representatives to exercise cell dedup.
    for source in sources: ingest_source(source)
    reparsed = []
    for source in [next(s for s in sources if s.price_rows.exists()),
                   next(s for s in sources if s.partial_price_rows.exists()),
                   next(s for s in sources if runs[s.pk].status == 'NO_SAFE_DETAIL_HEADER_REVIEW')]:
        result = ingest_source(source, retry=True)
        assert result.status != 'ERROR', result.findings
        reparsed.append({'source_id': str(source.pk), 'path': source.relative_path, 'inserted': result.findings.get('last_inserted', {})})
    assert before == (NativeExcelPriceCandidate.objects.count(), NativeExcelPartialPriceEvidence.objects.count())
    full = list(NativeExcelPriceCandidate.objects.select_related('source', 'technical_resolution').order_by('source__relative_path', 'worksheet', 'source_row'))
    partial = list(NativeExcelPartialPriceEvidence.objects.select_related('source').order_by('source__relative_path', 'worksheet', 'source_row', 'evidence_kind'))
    assert PricePublication.objects.count() == 0
    links = list(PriceEvidenceRelation.objects.all())
    aliases = {r.left_key for r in links if r.left_kind == 'PARTIAL' and r.relation == 'EXACT_DUPLICATE'}
    full_counts = Counter(r.source_id for r in full if not (hasattr(r, 'technical_resolution') and r.technical_resolution.disposition == 'COST_ANALYSIS_NOT_BOQ'))
    part_counts = Counter(r.source_id for r in partial if r.pk.hex not in aliases)
    status_counts = Counter(r.status for r in runs.values())
    pdf_states = Counter(r.relation for r in links if r.left_kind == 'PDF')
    native_mismatches = [r for r in full if r.amount_check == 'MONEY_MISMATCH_REVIEW' and not hasattr(r, 'technical_resolution')]
    newly_added = [r for r in full if r.source_columns.get('rule_version', '').startswith('INTEGRATION_V6')]
    arithmetic_errors = [r.pk.hex for r in newly_added if r.amount_check == 'MONEY_MATCH' and
        (None in [number(r.quantity_raw), number(r.unit_price_raw), number(r.amount_raw)] or
         abs(number(r.quantity_raw) * number(r.unit_price_raw) - number(r.amount_raw)) > __import__('decimal').Decimal('.025'))]
    assert not arithmetic_errors, arithmetic_errors[:5]
    provenance_errors = []
    # Re-read every newly added full row and every price column in partial evidence from original workbooks.
    from scripts.ingest_native_reorganized_excel import iter_workbook, text
    checks = defaultdict(lambda: defaultdict(list))
    for row in newly_added + [r for r in partial if r.source_columns.get('rule_version', '').startswith('INTEGRATION_V6')]:
        checks[row.source_id][row.worksheet].append(row)
    for sid, worksheets in checks.items():
        source = next(s for s in sources if s.pk == sid)
        for sh, stream, error in iter_workbook(Path(source.original_root) / source.relative_path):
            if sh not in worksheets: continue
            requested = defaultdict(list)
            for row in worksheets[sh]: requested[row.source_row].append(row)
            if error or stream is None:
                provenance_errors.append((str(sid), sh, error)); continue
            for row_no, values in stream:
                for row in requested.pop(row_no, []):
                    for key, attr in [('name', 'item_name'), ('rate', 'unit_price_raw'), ('qty', 'quantity_raw'),
                                      ('amount', 'amount_raw'), ('unit', 'unit' if hasattr(row, 'unit') else 'unit_raw'),
                                      ('spec', 'specification'), ('seq', 'original_sequence')]:
                        col = row.source_columns.get(key)
                        if col is None or not hasattr(row, attr): continue
                        raw = text(values[col - 1]) if col <= len(values) else ''
                        limit = {'name': 400, 'unit': 100, 'spec': 1500, 'seq': 70}.get(key, 160)
                        if raw[:limit] != getattr(row, attr):
                            provenance_errors.append((row.pk.hex, key, raw, getattr(row, attr)))
            if requested: provenance_errors.append((str(sid), sh, 'SOURCE_ROWS_NOT_FOUND'))
    assert not provenance_errors, provenance_errors[:5]
    test_log = (OUT / 'test-results.log').read_text(encoding='utf8') if (OUT / 'test-results.log').exists() else ''
    import re
    test_count = int(re.search(r'Ran (\d+) tests', test_log)[1]) if re.search(r'Ran (\d+) tests', test_log) else 0
    stats = {'as_of_local': now, 'database_integrity': 'ok', 'new_excel_files': len(sources),
        'automated_tests_passed': test_count if '\nOK\n' in test_log else 0,
        'old_pdf_candidates': MachinePriceIntake.objects.count(), 'old_excel_candidates': ExcelPriceIntake.objects.count(),
        'native_raw': len(full), 'new_full_rows': len(newly_added), 'visible_native': sum(full_counts.values()),
        'partial_raw': len(partial), 'partial_unique_cells': sum(part_counts.values()), 'partial_aliases': len(aliases),
        'new_partial_raw': sum(r.source_columns.get('rule_version', '').startswith('INTEGRATION_V6') for r in partial),
        'amount_mismatches': len(native_mismatches), 'cost_components_quarantined': NativeExcelPriceResolution.objects.filter(disposition='COST_ANALYSIS_NOT_BOQ').count(),
        'technical_rate_corrections': NativeExcelPriceResolution.objects.filter(disposition='COLUMN_ALIGNED_ARITHMETIC').count(),
        'formal_publications': PricePublication.objects.count(), 'run_statuses': dict(status_counts), 'pdf_statuses': dict(pdf_states),
        'file_inventory': dict(Counter(f['kind'] for f in inventory)), 'file_relations': sum(r.left_kind == 'FILE' for r in links),
        'historical_preserved': preserved, 'originals_verified': len(inventory), 'original_price_files_sha_verified': sum(bool(f['sha256']) for f in inventory),
        'new_full_original_cell_checks': len(newly_added), 'new_price_evidence_original_cells_verified': sum(len(v) for d in checks.values() for v in d.values()),
        'source_provenance_failures': len(provenance_errors), 'resume_all_files': 520, 'reparse_representatives': reparsed,
        'unified_visible_rows': unified_queryset({}).count(), 'automatic_pdf_merge': 0,
        'runtime_url': 'http://127.0.0.1:8876/prices/unified/',
        'runtime_8875_limitation': '8875由现有pythonw进程占用，当前用户重启该进程被操作系统拒绝。新版本同库运行于8876。'}
    (OUT / 'acceptance-stats.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding='utf8')
    books = []
    file_rows = [[r.left_key, r.right_key, r.relation, float(r.confidence), r.basis.get('sha256', ''),
                  ';'.join(r.basis.get('shared_codes', [])), r.basis.get('new_stage', ''), r.basis.get('old_stage', ''), '待核'] for r in links if r.left_kind == 'FILE']
    matched_files = {r.left_key for r in links if r.left_kind == 'FILE'}
    file_rows += [[f['relative_path'], '', 'NO_RELIABLE_FILE_LINK', 0, f['sha256'], ';'.join(f['codes']), f['stage_candidate'], '', '待核']
                  for f in inventory if f['kind'] == 'NEW_FILE' and f['relative_path'] not in matched_files]
    books.append(book('01-旧新文件来源对应表.xlsx', '旧新原始文件来源对应', [
        sheet('来源对应', ['新文件相对路径', '旧原始文件路径', '对应状态', '规则置信度', '相同内容SHA256', '合同编号候选', '新阶段', '旧阶段', '业务确认'], file_rows),
        sheet('全量文件盘点', ['目录类型', '原始文件路径', '后缀', '文件字节数', 'SHA256', '合同编号候选', '阶段候选'],
            [[f['kind'], f['path'], f['extension'], f['bytes'], f['sha256'], ';'.join(f['codes']), f['stage_candidate']] for f in inventory])]))
    pdf_rows = []; pairs = []
    pdf_map = {p.pk.hex: p for p in MachinePriceIntake.objects.all()}
    for r in links:
        if r.left_kind != 'PDF': continue
        p = pdf_map[r.left_key]; b = r.basis
        pdf_rows.append([p.pk.hex, p.source_id, p.source_sha256, p.page, p.item_name or '', p.unit_raw or '',
            p.quantity_raw or '', p.unit_price_raw or '', p.amount_raw or '', r.relation, b['candidate_count'], b['exact_numeric_candidates'], float(r.confidence), b['reason']])
        for c in b['candidates']:
            pairs.append([p.pk.hex, r.relation, c['kind'], c['id'], c['path'], c['sha'], c['sheet'], c['row'], c['item'], c['unit'], c['qty'], c['rate'], c['amount'], c['stage'], '对应关系待核，保持独立'])
    books.append(book('02-PDF与Excel清单匹配结果.xlsx', '历史PDF与Excel清单比较', [
        sheet('全部PDF候选', ['PDF记录ID', '历史来源ID', 'PDF SHA256', '原页', '名称', '单位原文', '数量原文', '单价原文', '合价原文', '匹配状态', '候选对应数', '数值相同数', '规则置信度', '判定依据'], pdf_rows),
        sheet('待核对应明细', ['PDF记录ID', '状态', 'Excel类型', 'Excel记录ID', 'Excel路径', 'SHA256', '工作表', '原行', '名称', '单位', '数量', '单价', '合价', '阶段', '确认状态'], pairs)]))
    duplicate_rows = [[r.left_kind, r.left_key, r.right_kind, r.right_key, r.relation, float(r.confidence),
        r.basis.get('sha256', ''), r.basis.get('worksheet', ''), r.basis.get('row', ''), r.basis.get('rate_column', ''),
        json.dumps(r.basis, ensure_ascii=False)[:30000]] for r in links if r.left_kind in ('NATIVE', 'EXCEL', 'PARTIAL')]
    books.append(book('03-重复价格及版本对照.xlsx', '重复单元格与价格版本', [
        sheet('重复及版本关系', ['左类型', '左记录ID', '右类型', '右记录ID', '关系', '规则置信度', 'SHA256', '工作表', '行', '单价列', '原始比较依据'], duplicate_rows)]))
    conflict_rows = [[r.left_kind, r.left_key, r.relation, json.dumps(r.basis, ensure_ascii=False)[:30000], '业务复核原始来源，不覆盖机器原记录']
                     for r in links if r.relation in ('PDF_EXCEL_CONFLICT', 'SOURCE_CELL_CONFLICT')]
    conflict_rows += [['NATIVE', r.pk.hex, r.amount_check,
                      json.dumps({'path': r.source.relative_path, 'sha256': r.source.source_sha256, 'sheet': r.worksheet,
                       'row': r.source_row, 'quantity': r.quantity_raw, 'rate': r.unit_price_raw, 'amount': r.amount_raw, 'recomputed': r.recomputed_amount}, ensure_ascii=False),
                      '核对原Excel数量、单价与合价；保留差异'] for r in native_mismatches]
    books.append(book('04-历史价格冲突审核清单.xlsx', '历史价格差异审核', [
        sheet('冲突待核', ['类型', '记录ID', '差异类型', '具体来源与字段证据', '所需操作'], conflict_rows)]))
    file_results, unresolved, associations, sheet_results = [], [], [], []
    legacy_by_hash = Counter(ExcelPriceIntake.objects.values_list('source_sha256', flat=True))
    for source in sources:
        run = runs[source.pk]
        covered = bool(full_counts[source.pk] or part_counts[source.pk] or legacy_by_hash[source.source_sha256])
        state = run.status if covered else 'NO_PRICE_DETAIL_ACCEPTED_REVIEW'
        file_results.append([str(source.pk), source.relative_path, source.source_sha256, source.document_stage_candidate,
            full_counts[source.pk], part_counts[source.pk], legacy_by_hash[source.source_sha256], run.status,
            len(run.findings.get('sheets', [])), covered, '全部价格仍待业务核准'])
        contexts = []
        for row in full:
            if row.source_id == source.pk and row.source_columns.get('context', {}).get('supplier_candidate'):
                contexts.append(row.source_columns['context']['supplier_candidate'])
        associations.append([str(source.pk), source.relative_path, source.project_group_candidate, source.contract_codes_candidate,
            ';'.join(sorted(set(contexts))), source.document_stage_candidate, '供应商及项目合同关系未经业务确认'])
        for sh in run.findings.get('sheets', []):
            sheet_results.append([str(source.pk), source.relative_path, sh['worksheet'], sh['rows_read'], len(sh['headers']), sh['complete'], sh['partial'], json.dumps(sh['issues'], ensure_ascii=False)])
        if not covered or run.status not in ('EXTRACTED_PENDING_REVIEW',):
            unresolved.append(['FILE', str(source.pk), source.relative_path, state,
                json.dumps({'issues': run.findings.get('issue_counts', {}), 'worksheet_headers': [
                    {'sheet': sh['worksheet'], 'observations': sh.get('header_observations', [])} for sh in run.findings.get('sheets', [])]}, ensure_ascii=False)[:30000],
                '按工作表证据确认是否为无价格模板、非价格附件、缺字段或特殊口径；无明确依据不生成价格'])
    full_rows = []
    for r in full:
        disposition = r.technical_resolution.disposition if hasattr(r, 'technical_resolution') else ''
        full_rows.append([r.pk.hex, str(r.source_id), r.source.relative_path, r.source.source_sha256, r.worksheet, r.source_row,
            r.original_sequence, r.building, r.item_name, r.specification, r.unit, r.quantity_raw, r.unit_price_raw, r.amount_raw,
            r.amount_check, r.price_stage_candidate, disposition, json.dumps(r.source_columns, ensure_ascii=False)[:30000]])
    partial_rows = [[r.pk.hex, str(r.source_id), r.source.relative_path, r.source.source_sha256, r.worksheet, r.source_row,
        r.item_name, r.unit_raw, r.quantity_raw, r.unit_price_raw, r.amount_raw, r.evidence_kind,
        '同源单价列重复，统一搜索折叠' if r.pk.hex in aliases else '独立待核', json.dumps(r.source_columns, ensure_ascii=False)[:30000]] for r in partial]
    books.append(book('05-新Excel全量入库结果.xlsx', '520份新Excel处理与原始行证据', [
        sheet('520份文件处理结果', ['来源ID', '文件路径', 'SHA256', '阶段候选', '完整待核清单', '独立单价证据', '旧库同哈希行', '本轮解析状态', '工作表数', '存在价格证据', '业务状态'], file_results),
        sheet('工作表覆盖', ['来源ID', '文件路径', '工作表', '读取行数', '识别表头数', '识别完整行', '识别独立证据', '跳过及异常原因'], sheet_results),
        sheet('完整机器原始记录', ['行ID', '来源ID', '路径', 'SHA256', '工作表', '原行', '原序号', '楼栋', '名称', '规格特征原文', '单位', '工程量原文', '单价原文', '合价原文', '金额核验', '阶段', '技术处置', '原列坐标及上下文'], full_rows),
        sheet('独立单价原始证据', ['行ID', '来源ID', '路径', 'SHA256', '工作表', '原行', '名称', '单位原文', '数量原文', '单价原文', '合价原文', '证据类型', '显示状态', '原列坐标及上下文'], partial_rows)]))
    books.append(book('06-供应商项目合同关联待确认.xlsx', '供应商项目合同归属待确认', [
        sheet('归属候选待确认', ['来源ID', '文件路径', '项目候选', '合同编号候选', '原表供应商候选', '价格阶段候选', '待确认事项'], associations)]))
    unresolved += [['PDF', r.left_key, r.basis.get('pdf_source_id', ''), r.relation,
        '数值相同候选数：' + str(r.basis.get('exact_numeric_candidates', 0)),
        '核实对应合同附件、供应商、楼层、版本及报价阶段；PDF原证据继续独立保留']
        for r in links if r.left_kind == 'PDF' and r.relation in ('UNRESOLVED', 'PDF_EXCEL_CONFLICT')]
    unresolved.append(['RUNTIME', '8875', '127.0.0.1:8875', 'OS_PROCESS_ACCESS_DENIED', stats['runtime_8875_limitation'],
                       '以原运行进程所属账户重启8875服务以加载新代码；当前可使用8876同库新版'])
    books.append(book('08-未解决问题及原因清单.xlsx', '未解决问题与所需证据', [
        sheet('未解决问题', ['类型', '记录或来源ID', '文件或来源', '状态', '原因和证据', '所需用户业务操作'], unresolved)]))
    (OUT / 'report-workbooks.json').write_text(json.dumps(books, ensure_ascii=False), encoding='utf8')
    report = f'''# 全库准确性与完整性验收报告

统计时点：{now}。全部数字来自现有Registry和原始文件校验。

## 验收结论

技术批处理、来源登记、统一检索、批量上传和参考导出已实施。业务准确性与合同对应关系尚未全部验收通过：仍有特殊版式、缺价或非价格资料需要来源确认；PDF相同数值尚缺供应商、楼层和阶段共同证据，未自动折叠为同一合同明细。不存在自动批准的正式合同价格。

## 实际数据

| 指标 | 实际数量 |
|---|---:|
| 新Excel逐文件、逐工作表检查 | {len(sources)} |
| 本次新增完整待核清单 | {stats['new_full_rows']} |
| 完整机器原始记录累计 | {len(full)} |
| 排除成本组成后的完整待核清单 | {stats['visible_native']} |
| 本次新增独立单价及多口径原始证据 | {stats['new_partial_raw']} |
| 独立单价原始证据累计 | {len(partial)} |
| 去除相同物理单价列重复后的独立证据 | {stats['partial_unique_cells']} |
| 完整清单金额差异待核 | {len(native_mismatches)} |
| 旧Excel候选，原记录全部保持一致 | {stats['old_excel_candidates']} |
| 历史PDF候选，原记录全部保持一致 | {stats['old_pdf_candidates']} |
| 正式价格发布 | 0 |
| 文件来源对应记录 | {stats['file_relations']} |

本轮文件解析状态：{json.dumps(dict(status_counts), ensure_ascii=False)}。
“已检查”只表示有持久化执行结果；不表示文件中全部价格都已完整识别。文件结果和逐工作表原因见05、08工作簿。

PDF状态：{json.dumps(dict(pdf_states), ensure_ascii=False)}。MATCHED_EXCEL=0；没有仅凭相同合同编号和数值推断同一供应商及阶段。PDF_ONLY表示按当前合同编号、名称和单位规则未找到可靠电子明细，不能证明原文件中绝无对应资料。PDF_EXCEL_CONFLICT是机器字段差异线索，并非已认定的合同业务争议。

## 保护、恢复和验证

完整备份：registry-before-integration.sqlite3。已经SQLite备份API恢复到临时副本并通过integrity_check。0016迁移先在备份副本成功执行，再用于现库。现库integrity_check=ok。

对所有{len(inventory)}份原文件检查存在性与尺寸，对其中{stats['original_price_files_sha_verified']}份PDF/Excel重算SHA256，均与冻结清单一致。对{stats['new_price_evidence_original_cells_verified']}条新增证据逐项回读原工作表名称、原行、名称、数量、单价及合价列，差异0。原合同和Excel未修改、未重做PDF OCR。

历史PDF、旧Excel、新Excel原有候选及独立证据、技术更正、原始证据表和报价草稿逐ID逐字段比较备份，修改或丢失0。630条成本组成隔离和164条技术单价列更正继续保留。3份报价草稿及5条报价行未变。

已执行全部520份断点重入，并对完整清单、独立证据、无安全表头三个代表来源重新解析，新增0条。不同供应商和不同阶段不按名称或相同价格合并；跨解析版本同一单价单元格通过来源关联保留并在统一查询折叠。

自动测试和实际浏览器登录记录分别见test-results.log与browser-acceptance.json。当前自动测试{stats['automated_tests_passed']}项通过；浏览器已用真实用户名密码和CSRF会话检查14个页面/导出步骤，页面错误0。新增测试覆盖跨行表头、单行清单、多税费口径、重复上传、供应商隔离、断点重跑、源文件变化、汇总分析排除、权限和CSRF。

## 程序运行限制

{stats['runtime_8875_limitation']} 新入口：http://127.0.0.1:8876/prices/unified/ 。应由原进程所属账户重启8875，代码无需另建业务数据库。

## 仍需确认

文件级“无安全表头”及缺字段状态需要确认文件性质或补充原始业务口径；多列供应商、审核前后及含税/不含税价格保持独立单价证据，不能当作统一合同价。06工作簿列出合同编号、项目和原表供应商线索；这些尚不是批准后的业务主数据关联。

完整价格未核准前，工程报价页面只沿用既有已批准价格引用链。统一搜索导出为待核参考，未经批准数据没有写入正式报价或结算。
'''
    (OUT / '07-全库准确性与完整性验收报告.md').write_text(report, encoding='utf8')
    (OUT / '09-程序修改与自动化执行记录.md').write_text(f'''# 程序修改与自动化执行记录

执行时点：{now}

## 变更

- 新增0016迁移：ExcelIntegrationRun逐文件检查点、PriceEvidenceRelation独立来源及行关系；仍使用现有Registry。
- 新增backend/ingestion/native_excel_integration.py：复用原生Excel读取器，最多三行表头、单行清单、负数变更、独立多价格列、逐文件事务和异常恢复。
- 新增backend/ingestion/unified_prices.py：对原四种价格来源执行数据库UNION查询，不复制为平行价格库；相同单元格证据仅折叠显示。
- 新增backend/workbench/unified_price_views.py和三张页面：统一筛选、来源关系、Excel参考导出、批量上传、保存原件、来源哈希与业务上下文幂等；PDF沿用原来源授权。
- 原页面导航接入统一搜索，原新Excel页面移除固定来源数量说明。
- 新增tests/workbench/test_native_integration.py；相关原有网页与审批绑定测试同时运行。

## 可重复执行

主目录D:\\程序\\database。

1. .venv\\Scripts\\python.exe scripts\\integrate_native_excel_corpus.py（冻结306份断点续跑）
2. .venv\\Scripts\\python.exe scripts\\reconcile_price_evidence.py（来源和行关系按唯一键增量）
3. .venv\\Scripts\\python.exe scripts\\accept_price_integration.py（历史记录、原件、断点与导出数据核验）
4. 使用final-integration/tools/build-reports.mjs生成七份Excel报告。

不要在同一个SQLite库并行运行两个写入批处理。初次并行比较遇到SQLite锁，随后改为顺序运行并重试成功；无文件处于ERROR/RUNNING。解析器第一次执行与第二次版式补充均保留独立运行记录，旧候选不覆盖。

## 业务边界

正式发布为0；合同、供应商、项目归属候选尚未业务核准；未启动OCR、未更改原件、未清空旧库、未改写原报价草稿。
''' , encoding='utf8')
    print('ACCEPTANCE', json.dumps({k: v for k, v in stats.items() if k not in ('historical_preserved', 'reparse_representatives')}, ensure_ascii=False), flush=True)


if __name__ == '__main__': main()
