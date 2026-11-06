import uuid
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from backend.analysis import estimate, evidence_groups, model_analysis, model_runtime, services, work_steps
from backend.core.models import CostAnalysisReport
from backend.core.validation import canonical_digest
from tests.workbench.test_function_integration import FunctionIntegrationTests as Fixture

REQUIREMENT = 'A座办公区域更换50套LED筒灯，包括旧灯具拆除、新灯具供货及安装'


def price(item, rate, project='004 C座改造', spec='', unit='个', **extra):
    row = {'item': item, 'spec': spec, 'unit_value': unit, 'rate': str(rate), 'rate_decimal': Decimal(str(rate)), 'kind': 'NATIVE',
           'item_id': str(uuid.uuid5(uuid.NAMESPACE_OID, f'{item}{rate}{project}')), 'key': f'NATIVE:{item}{rate}{project}', 'fingerprint': 'f', 'path': f'100 {project}/合同/清单.xlsx',
           'sheet': 'S', 'row': extra.pop('row', 1), 'sha': f'{project}{rate}', 'source_url': '/x/', 'stage': 'CONTRACT_ATTACHMENT', 'project': project, 'year': '', **extra}
    return row


def assessed(rows, requirement=REQUIREMENT):
    items, name = estimate.decompose(requirement)
    estimate.prepare(rows, requirement)
    for row in rows:
        estimate.finish(row)
    focus = estimate.one_per_source_row(estimate.relevant_rows(rows, name))
    wanted = estimate.wanted_spec(requirement)
    return [estimate.assess_item(item, focus, name, wanted) if item['category'] != '其他' else estimate.assess_other(item, rows) for item in items]


class BreakdownTests(SimpleTestCase):
    def test_replacement_splits_into_demolition_supply_install_and_open_work(self):
        items, name = estimate.decompose(REQUIREMENT)
        self.assertEqual(name, '筒灯')
        required = [i for i in items if i['required']]
        self.assertEqual([i['category'] for i in required], ['拆除', '供货', '安装'])
        self.assertEqual({(i['quantity'], i['unit'], i['quantity_basis']) for i in required}, {('50', '套', '需求明确')})
        self.assertTrue(all(i['quantity'] == '' for i in items if not i['required']))

    def test_quantity_wording_and_missing_quantity(self):
        self.assertEqual(estimate.decompose('更换五十盏筒灯')[0][0]['quantity'], '50')
        self.assertEqual(estimate.decompose('更换LED筒灯')[0][0]['quantity'], '')

    def test_only_the_named_work_is_listed(self):
        self.assertEqual([i['category'] for i in estimate.decompose('拆除20个筒灯')[0]], ['拆除'])
        self.assertEqual(estimate.decompose('空调系统维保')[0], [])

    def test_price_scope_comes_from_the_line_wording(self):
        cases = {'提供LED筒灯及附件': 'supply', '提供人工安装LED筒灯及附件（不含管线)': 'install', '提供及安装筒灯': 'supply_install',
                 '筒灯拆除恢复': 'demolish_restore', '拆除现有筒灯并重新安装': 'demolish_restore', '筒灯拆除': 'demolish',
                 '租区筒灯安装（飞利浦）': 'install_unclear', '筒灯': 'unlabelled'}
        for text, scope in cases.items():
            self.assertEqual(estimate.price_scope(text), scope, text)
        self.assertEqual(estimate.price_scope('LED筒灯', material_list=True), 'supply')


class SourceContextTests(SimpleTestCase):
    def test_audited_and_reported_columns_are_told_apart(self):
        table = {2: ['序号', '名称', '规格型号', '单位', '施工方上报', '', '', '咨询审核', '', ''],
                 3: ['', '', '', '', '工程量', '单价', '合计', '工程量', '单价', '合计'],
                 12: ['9', '筒灯拆除恢复', '', '个', '2', '95', '190', '2', '35', '70']}
        audited = estimate.row_context(table, 12, Decimal('35'))
        reported = estimate.row_context(table, 12, Decimal('95'))
        self.assertTrue(audited['audited'])
        self.assertFalse(audited['reported'])
        self.assertTrue(reported['reported'])
        self.assertEqual(audited['other_prices'][0]['value'], '95.00')

    def test_tax_columns_and_brand_are_read_from_the_header(self):
        table = {5: ['序号', '物料编号', '材料名称', '品牌', '规格型号', '单位', '供应商', '不含税单价（元）', '税率%', '税额', '含税单价（元）'],
                 25: ['20', 'GC-1', 'LED筒灯', '奔豪', '4W', '套', '泰博瑞达', '28.31858', '13', '3.68', '32']}
        included = estimate.row_context(table, 25, Decimal('32'))
        self.assertEqual((included['tax'], included['brand'], included['supplier'], included['material_code']), ('included', '奔豪', '泰博瑞达', 'GC-1'))
        self.assertEqual(estimate.row_context(table, 25, Decimal('28.31858'))['tax'], 'excluded')

    def test_two_columns_of_one_row_are_one_price(self):
        one = price('LED筒灯', 198, tax='included', row=387)
        two = price('LED筒灯', '175.22', tax='excluded', row=387)
        two['sha'] = one['sha']
        for row in (one, two):
            estimate.prepare([row], REQUIREMENT)
            estimate.finish(row)
        self.assertEqual([r['rate'] for r in estimate.one_per_source_row([two, one])], ['198'])


class ComparisonTests(SimpleTestCase):
    def test_repeated_records_are_not_counted_as_samples(self):
        rows = [price('提供人工安装LED筒灯（不含管线)', 125, row=n) for n in range(1, 25)]
        install = assessed(rows)[2]
        self.assertEqual(install['comparable_records'], 24)
        self.assertEqual(install['comparable_samples'], 1)
        self.assertEqual(install['status'], 'limited')

    def test_lump_sum_area_and_bundled_prices_stay_references(self):
        rows = [price('拆除现有筒灯并重新安装', 630, unit='项'), price('筒灯拆除恢复', 35), price('吊顶拆除', 42, spec='含灯具拆除', unit='㎡')]
        demolition = assessed(rows)[0]
        self.assertEqual(demolition['status'], 'unpriceable')
        self.assertEqual(demolition['cohorts'], [])
        self.assertEqual(demolition['reference_distinct'], 3)

    def test_median_needs_three_samples_from_two_sources(self):
        rows = [price('提供人工安装LED筒灯', rate, project=project) for rate, project in ((70, 'A'), (80, 'A'), (90, 'A'))]
        self.assertFalse(assessed(rows)[2]['cohorts'][0]['reliable'])
        rows[2] = price('提供人工安装LED筒灯', 90, project='B')
        cohort = assessed(rows)[2]['cohorts'][0]
        self.assertTrue(cohort['reliable'])
        self.assertEqual((cohort['low'], cohort['median'], cohort['high']), ('70.00', '80.00', '90.00'))

    def test_widely_spread_prices_form_no_median(self):
        rows = [price('提供人工安装LED筒灯', rate, project=project) for rate, project in ((10, 'A'), (50, 'B'), (90, 'C'))]
        item = assessed(rows)[2]
        self.assertFalse(item['cohorts'][0]['reliable'])
        self.assertEqual(item['status'], 'dispersed')

    def test_unnamed_products_are_never_one_cohort(self):
        rows = [price('提供LED筒灯及附件', rate, project=project) for rate, project in ((300, 'A'), (320, 'B'), (340, 'C'))]
        self.assertFalse(assessed(rows)[1]['cohorts'][0]['reliable'])

    def test_named_model_must_be_confirmed_by_the_line(self):
        rows = [price('提供LD05筒灯及附件', 372, project='A'), price('提供LD04筒灯及附件', 325, project='B'), price('提供LED筒灯及附件', 300, project='C')]
        supply = assessed(rows, '提供并安装30套LD05筒灯')[0]
        self.assertEqual([s['rate2'] for c in supply['cohorts'] for s in c['rows']], ['372.00'])
        self.assertEqual(supply['reference_distinct'], 2)


class CalculationTests(SimpleTestCase):
    def rows(self):
        return ([price('提供LD05筒灯及附件', rate, project=project) for rate, project in ((350, 'A'), (372, 'B'), (380, 'C'))]
                + [price('提供人工安装筒灯（不含管线)', rate, project=project) for rate, project in ((60, 'A'), (75, 'B'), (125, 'C'))])

    def test_total_needs_every_required_item_priced(self):
        items = assessed(self.rows())
        cost = estimate.calculate(items)
        self.assertIsNone(cost['total'])
        self.assertEqual(cost['gaps'][0]['title'], '拆除旧LED筒灯')
        conclusion = ' '.join(estimate.conclusions(REQUIREMENT, items, cost, None))
        self.assertIn('不足以形成完整总价', conclusion)

    def test_total_is_the_sum_of_recorded_calculations(self):
        cost = estimate.calculate(assessed(self.rows(), '提供并安装30套LD05筒灯'))
        self.assertEqual(cost['total'], {'low': '12300.00', 'median': '13410.00', 'high': '15150.00'})
        self.assertTrue(estimate.recheck(cost))
        self.assertEqual(cost['lines'][0]['formula_median'], '30 × 372.00')

    def test_recheck_finds_an_altered_amount(self):
        cost = estimate.calculate(assessed(self.rows(), '提供并安装30套LD05筒灯'))
        cost['lines'][0]['amount_median'] = '1.00'
        self.assertFalse(estimate.recheck(cost))

    def test_missing_quantity_gives_prices_but_no_amount(self):
        cost = estimate.calculate(assessed(self.rows(), '提供并安装LD05筒灯'))
        self.assertEqual((cost['lines'], cost['total']), ([], None))

    def test_reference_price_is_shown_apart_and_never_summed(self):
        rows = self.rows() + [price('筒灯拆除恢复', 35)]
        items = assessed(rows)
        cost = estimate.calculate(items)
        sensitivity = estimate.reference_sensitivity(items)
        self.assertEqual(sensitivity[0]['amount'], '1750.00')
        self.assertEqual(cost['fixed_subtotal']['median'], '22350.00')
        self.assertIsNone(cost['total'])


class ReportTests(Fixture):
    def report(self, breakdown):
        payload = {'rows': [], 'estimate': breakdown, 'search': {}, 'understanding_model': {}, 'missing': [], 'limitations': [], 'filters': {}}
        return CostAnalysisReport.objects.create(owner=self.actor, requirement=REQUIREMENT, payload=payload, snapshot_sha256=canonical_digest(payload))

    def test_changed_source_invalidates_the_report(self):
        row = services.enrich(self.raw_row())
        report = self.report({'work_items': [], 'evidence': [{'kind': row['kind'], 'item_id': row['item_id'], 'fingerprint': row['fingerprint']}]})
        self.assertEqual(services.checked_report(self.actor, report).pk, report.pk)
        from backend.core.models import NativeExcelPriceCandidate
        NativeExcelPriceCandidate.objects.filter(pk=row['item_id']).update(unit_price_raw='999')
        with self.assertRaises(ValidationError):
            services.checked_report(self.actor, report)

    def raw_row(self):
        return self.selected()[0]

    def test_page_and_workbook_follow_the_report_structure(self):
        rows = [price('提供人工安装LED筒灯（不含管线)', rate, project=project) for rate, project in ((60, 'A'), (75, 'B'), (125, 'C'))]
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            breakdown = estimate.build(self.actor, REQUIREMENT, {})
        breakdown['evidence'] = []
        report = self.report(breakdown)
        response = self.client.get(f'/analysis/reports/{report.pk}/')
        page = response.content.decode()
        for heading in ('一、工程概况', '二、工程内容拆解', '三、历史案例比较', '四、价格分析', '五、费用测算', '六、风险提示', '七、综合结论', '八、原始资料依据', '附录：历史案例检索详情'):
            self.assertIn(heading, page)
        self.assertIn('未形成完整总价', page)
        import io
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(services.report_workbook(report)))
        self.assertEqual(book.sheetnames[:5], ['工程造价参考报告', '可比样本', '仅参考案例', '原始资料依据', '附录-历史案例'])
        self.assertIsInstance(book['可比样本']['C2'].value, (int, float))


def model_report():
    return {'overview': '本工程为灯具更换。', 'breakdown': '分为拆除、供货、安装。', 'comparison': '安装有 3 个可用样本。', 'craft': '工艺一致。', 'risks': ['规格未定。']}


# infer reads the model connection from system settings; these tests run without a database.
# The built-in endpoint: the project key file (read_text is patched) may only go there.
CONNECTION = {'endpoint': model_runtime.ENDPOINT, 'model': 'fake-model', 'ai_key_env': ''}


@override_settings(ANALYSIS_MODEL_FULL_DATA=False)
class ModelLayerTests(SimpleTestCase):
    """Restricted mode: desensitized features only, and the model may only narrow."""
    def requirement(self):
        return '提供并安装30套LD05筒灯'

    def rows(self):
        return ([price('提供LD05筒灯及附件（中建某某装饰有限公司）', 350, project='A', supplier='泰博瑞达'),
                 price('提供LD05筒灯及附件', 372, project='B'), price('提供LD05筒灯及附件', 380, project='C')]
                + [price('提供人工安装筒灯（不含管线)', rate, project=project) for rate, project in ((60, 'A'), (75, 'B'), (125, 'C'))])

    def test_desensitize_removes_identity_and_keeps_technical_words(self):
        text = model_analysis.desensitize('融科资讯中心A座5层更换50套LED筒灯，中建某某装饰有限公司报价1200元，合同RK-F-GC-2026-030，泰博瑞达', ['泰博瑞达'])
        for word in ('融科', 'A座', '5层', '中建', '1200', 'RK-F', '泰博瑞达'):
            self.assertNotIn(word, text)
        self.assertIn('50套LED筒灯', text)

    def test_plan_keeps_only_quantities_the_requirement_states(self):
        plan = model_analysis.clean_plan({'work_items': [{'title': '安装', 'category': '安装', 'quantity': '50', 'unit': '套'}, {'title': '清运', 'category': '其他', 'quantity': '3', 'unit': '车'}]}, '更换50套LED筒灯')
        self.assertEqual([item['quantity'] for item in plan['work_items']], ['50', ''])

    def test_plan_rejects_an_unknown_category(self):
        with self.assertRaises(ValidationError):
            model_analysis.clean_plan({'work_items': [{'title': '安装', 'category': '编造'}]}, '更换50套LED筒灯')

    def test_review_rejects_an_unknown_candidate(self):
        with self.assertRaises(ValidationError):
            model_analysis.clean_reviews({'reviews': [{'id': 'C9', 'class': '可比', 'reason': '一致'}]}, {'C1'})

    def test_review_needs_a_reason(self):
        with self.assertRaises(ValidationError):
            model_analysis.clean_reviews({'reviews': [{'id': 'C1', 'class': '可比', 'reason': ''}]}, {'C1'})

    def test_text_with_its_own_number_is_discarded(self):
        self.assertEqual(model_analysis.clean_text('安装有 3 个样本', {'3'}), '安装有 3 个样本')
        self.assertEqual(model_analysis.clean_text('安装约 6000 元', {'3'}), '')
        self.assertEqual(model_analysis.clean_text('安装约 [金额]', {'3'}), '')

    def build(self, side_effect):
        with patch.object(estimate, 'pool', return_value=self.rows()), patch.object(estimate, 'read_sources'), \
                patch('backend.suppliers.models.Supplier.objects.values_list', return_value=['泰博瑞达']), \
                patch.object(model_runtime, 'infer', side_effect=side_effect) as call:
            return estimate.build(None, self.requirement(), {}, remote_authorized=True), call

    def test_nothing_is_sent_without_authorization(self):
        with patch.object(estimate, 'pool', return_value=self.rows()), patch.object(estimate, 'read_sources'), patch.object(model_runtime, 'infer') as call:
            result = estimate.build(None, self.requirement(), {})
        call.assert_not_called()
        self.assertEqual(result['model_run']['mode'], 'local')

    def responses(self, reviews=None):
        def reply(system, payload, **kwargs):
            if '分项事实' in payload:
                return model_report(), {'model': 'TEST', 'elapsed_seconds': 1}
            if '候选' in payload:
                ids = [c['id'] for c in payload['候选']]
                wanted = reviews(ids) if reviews else [{'id': i, 'class': '可比', 'reason': '范围一致'} for i in ids]
                return {'reviews': wanted, 'analysis': '工艺一致'}, {'model': 'TEST', 'elapsed_seconds': 1}
            return {'summary': '更换灯具', 'work_items': [{'title': '新筒灯供货', 'category': '供货', 'quantity': '30', 'unit': '套', 'material': 'LED筒灯'}], 'conditions': ['开孔尺寸']}, {'model': 'TEST', 'elapsed_seconds': 1}
        return reply

    def test_outbound_payload_has_no_price_supplier_project_or_path(self):
        result, call = self.build(self.responses())
        sent = str([c.args[1] for c in call.call_args_list])
        for word in ('372', '350.00', '泰博瑞达', '中建', '清单.xlsx', '100 A'):
            self.assertNotIn(word, sent)
        self.assertEqual(result['model_run']['mode'], 'model')
        self.assertIn('开孔尺寸', result['questions'])

    def test_program_calculates_and_model_text_gets_program_values(self):
        result, _ = self.build(self.responses())
        self.assertEqual(result['cost']['total'], {'low': '12300.00', 'median': '13410.00', 'high': '15150.00'})
        self.assertTrue(estimate.recheck(result['cost']))
        self.assertNotIn('conclusion', result['narrative'])
        self.assertNotIn('cost', result['narrative'])

    def test_model_can_narrow_but_not_widen(self):
        def reviews(ids):
            return [{'id': i, 'class': '不适用', 'reason': '规格不同', 'evidence': '名称'} for i in ids[:1]] + [{'id': i, 'class': '可比', 'reason': '一致'} for i in ids[1:]]
        result, _ = self.build(self.responses(reviews))
        install = result['work_items'][1]
        self.assertTrue(install['cohorts'][0]['rejected'])
        self.assertEqual(install['status'], 'unpriceable')
        self.assertEqual(install['cohorts'][0]['median'], '75.00')
        self.assertIsNone(result['cost']['total'])

    def test_any_failure_leaves_the_local_report(self):
        result, _ = self.build(ValidationError('连接失败'))
        self.assertEqual(result['model_run']['mode'], 'local_fallback')
        self.assertIsNone(result['narrative'])
        self.assertEqual(result['cost']['total']['median'], '13410.00')

    def test_internal_wording_in_model_text_is_discarded(self):
        self.assertEqual(model_analysis.clean_text('无总价占位符，未形成完整总价', set()), '')

    def test_rule_scope_note_is_not_reworded_by_the_model(self):
        items = [{'title': '安装', 'category': '安装', 'note': '不含新增管线', 'required': True}]
        plan = {'work_items': [{'title': '安装', 'category': '安装', 'quantity': '', 'unit': '套', 'material': '筒灯', 'specification': '', 'note': '含接线调试', 'words': []}]}
        self.assertEqual(estimate.merge_plan(items, plan)[0]['note'], '不含新增管线')

    def test_truncated_model_output_is_refused(self):
        import io, json
        response = io.BytesIO(json.dumps({'choices': [{'finish_reason': 'length', 'message': {'content': '{"a"'}}]}).encode())
        response.__enter__ = lambda: response
        response.__exit__ = lambda *args: None
        with patch('urllib.request.OpenerDirector.open', return_value=response), patch('pathlib.Path.read_text', return_value='k'), patch('backend.assistant.config.current', return_value=CONNECTION):
            with self.assertRaises(ValidationError) as caught:
                model_runtime.infer('合成', {'x': 1}, remote_authorized=True)
        self.assertIn('截断', caught.exception.messages[0])

    def test_one_failed_item_keeps_the_other_classifications(self):
        reply = self.responses()

        def flaky(system, payload, **kwargs):
            if payload.get('类别') == '安装':
                raise ValidationError('HTTP 504')
            return reply(system, payload, **kwargs)
        result, _ = self.build(flaky)
        self.assertEqual(result['model_run']['mode'], 'partial')
        self.assertEqual(result['model_run']['failures'][0]['stage'], '价格分类：新筒灯安装')
        self.assertEqual(result['cost']['total']['median'], '13410.00')

    def test_http_status_is_reported_on_failure(self):
        import urllib.error
        failure = urllib.error.HTTPError('https://x', 504, 'gateway', {}, None)
        with patch('urllib.request.OpenerDirector.open', side_effect=failure), patch('pathlib.Path.read_text', return_value='k'), patch('backend.assistant.config.current', return_value=CONNECTION):
            with self.assertRaises(ValidationError) as caught:
                model_runtime.infer('合成', {'x': 1}, remote_authorized=True)
        self.assertIn('HTTP 504', caught.exception.messages[0])

    def test_verdict_does_not_overwrite_the_product_model(self):
        items = assessed(self.rows(), '提供并安装30套LD05筒灯')
        cohort = items[0]['cohorts'][0]
        estimate.apply_review(items, {'reviews': {items[0]['title']: {cohort['name']: {'class': '可比', 'reason': '一致', 'evidence': '名称'}}}, 'analysis': {}})
        self.assertEqual(cohort['rows'][0]['model'], 'LD05')
        self.assertEqual(cohort['verdict']['class'], '可比')

    def test_each_work_item_is_classified_by_group(self):
        _, call = self.build(self.responses())
        reviews = [c.args[1] for c in call.call_args_list if '候选' in c.args[1]]
        self.assertEqual([payload['类别'] for payload in reviews], ['供货', '安装'])
        self.assertTrue(all(candidate['类型'] == '价格分组' for payload in reviews for candidate in payload['候选']))

    def test_narrative_with_an_invented_amount_is_discarded(self):
        reply = self.responses()

        def silent(system, payload, **kwargs):
            if '分项事实' in payload:
                return {**model_report(), 'overview': '总价约 9000 元。'}, {'model': 'TEST', 'elapsed_seconds': 1}
            return reply(system, payload, **kwargs)
        result, _ = self.build(silent)
        self.assertIsNone(result['narrative'])
        self.assertEqual(result['model_run']['failures'][0]['stage'], '报告撰写')


class AreaRequirementTests(SimpleTestCase):
    """Area-measured work takes a different path from countable fixtures."""
    TEXT = 'A座8层约50㎡办公室装修恢复，需要拆除原吊顶、重新安装石膏板吊顶，并完成乳胶漆修复。'

    def rows(self):
        return ([price('石膏板吊顶拆除', rate, project=project, unit='㎡') for rate, project in ((30, 'A'), (35, 'B'), (42, 'C'))]
                + [price('石膏板吊顶', rate, project=project, unit='㎡') for rate, project in ((180, 'A'), (210, 'B'), (240, 'C'))]
                + [price('乳胶漆修复', 45, project='A', unit='㎡'), price('石膏板吊顶拆除', 3000, project='D', unit='项')])

    def build(self, **kwargs):
        with patch.object(estimate, 'pool', return_value=self.rows()), patch.object(estimate, 'read_sources'), \
                patch('backend.suppliers.models.Supplier.objects.values_list', return_value=[]):
            return estimate.build(None, self.TEXT, {}, **kwargs)

    def test_local_report_prices_by_area_and_keeps_quantities_open(self):
        result = self.build()
        items = result['work_items']
        self.assertEqual([i['title'] for i in items], ['拆除吊顶', '安装石膏板吊顶', '乳胶漆修复'])
        self.assertEqual([i['status'] for i in items], ['unit_only', 'unit_only', 'limited'])
        self.assertEqual(items[0]['cohorts'][0]['median'], '35.00')
        self.assertEqual(items[0]['reference_distinct'], 1)
        self.assertIsNone(result['cost']['total'])
        self.assertTrue(all(i['quantity'] == '' for i in items))

    def test_authorized_report_uses_the_same_program_results(self):
        def reply(system, payload, **kwargs):
            if '候选' in payload:
                return {'reviews': [{'id': c['id'], 'class': '可比', 'reason': '范围一致'} for c in payload['候选']], 'analysis': '工艺一致'}, {'model': 'TEST', 'elapsed_seconds': 1}
            if '分项事实' in payload:
                return {'overview': '办公室装修恢复。', 'breakdown': '三项。', 'comparison': '可比。', 'craft': '一致。', 'risks': []}, {'model': 'TEST', 'elapsed_seconds': 1}
            return {'summary': '恢复', 'work_items': [{'title': '拆除吊顶', 'category': '拆除', 'quantity': '50', 'unit': '㎡', 'keywords': ['吊顶']}], 'conditions': []}, {'model': 'TEST', 'elapsed_seconds': 1}
        with patch.object(model_runtime, 'infer', side_effect=reply):
            result = self.build(remote_authorized=True)
        self.assertEqual(result['model_run']['mode'], 'model')
        self.assertEqual(result['work_items'][0]['cohorts'][0]['median'], '35.00')
        self.assertIsNone(result['cost']['total'])

    def test_a_verdict_stays_with_the_item_it_was_judged_for(self):
        shared = price('石膏板吊顶', 200, project='A', unit='㎡')
        sample = estimate.prepare([shared], self.TEXT)[0]
        estimate.finish(sample)
        pointer = estimate.sample_pointer(sample, [])
        items = [{'title': title, 'required': True, 'quantity': '', 'cohorts': [estimate.summarise('组', [dict(pointer)], 1)], 'references': []} for title in ('甲', '乙')]
        estimate.apply_review(items, {'reviews': {'甲': {'组': {'class': '参考', 'reason': '只对甲', 'evidence': ''}}}, 'analysis': {}})
        self.assertTrue(items[0]['cohorts'][0]['rejected'])
        self.assertNotIn('verdict', items[1]['cohorts'][0])


class EvidenceGroupTests(SimpleTestCase):
    def test_line_belongs_reads_the_name_not_the_specification(self):
        step = {'action': '安装', 'objects': ['石膏板', '吊顶']}
        self.assertTrue(work_steps.line_belongs(step, '石膏板吊顶'))
        self.assertTrue(work_steps.line_belongs(step, '通道双层石膏板吊顶（含乳胶漆）'))
        self.assertFalse(work_steps.line_belongs(step, '提供及安装白色乳胶漆在石膏板天花'))
        self.assertFalse(work_steps.line_belongs(step, '石膏板吊顶刮腻子两遍'))
        self.assertFalse(work_steps.line_belongs(step, '拆除石膏板吊顶'))

    def test_repaint_excludes_other_substrates_and_removal(self):
        step = {'action': '修复', 'objects': ['乳胶漆']}
        self.assertTrue(work_steps.line_belongs(step, '原顶乳胶漆'))
        self.assertFalse(work_steps.line_belongs(step, '管道油漆'))
        self.assertFalse(work_steps.line_belongs(step, '涂料面层、基层清除'))

    def test_conditions_a_line_does_not_state_are_pending(self):
        row = {'item': '吊顶拆除（一层）', 'text': '吊顶拆除（一层）', 'attributes': estimate.product_attributes(''), 'unit_value': '', 'scope': 'unlabelled', 'stage_label': '阶段未确认'}
        facts = evidence_groups.dimensions(row)
        self.assertEqual(facts['名称'], '吊顶拆除')
        self.assertEqual({facts[key] for key in ('工艺', '规格', '单位', '供料范围', '含税', '阶段')}, {'待确认'})

    def test_different_stages_are_different_groups(self):
        rows = [price('吊顶拆除', 30, project='A', unit='㎡'), price('吊顶拆除', 35, project='B', unit='㎡', stage='QUOTATION')]
        rows[1]['path'] = '100 B/报价/清单.xlsx'
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, '拆除原吊顶', {})
        self.assertEqual(len(result['work_items'][0]['cohorts']), 2)

    def test_simulated_records_are_not_market_prices(self):
        rows = [price('【模拟手册】吊顶拆除', 100, unit='㎡'), price('吊顶拆除', 30, unit='㎡')]
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, '拆除原吊顶', {})
        self.assertEqual(result['work_items'][0]['comparable_samples'], 1)


@override_settings(ANALYSIS_MODEL_FULL_DATA=False)
class PreflightTests(SimpleTestCase):
    def report(self, rows, text='拆除原吊顶', **kwargs):
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'), \
                patch('backend.suppliers.models.Supplier.objects.values_list', return_value=[]):
            return estimate.build(None, text, {}, **kwargs)

    def rows(self):
        return [price('吊顶拆除', rate, project=project, unit='㎡') for rate, project in ((30, 'A'), (35, 'B'), (42, 'C'))]

    def test_every_usable_group_is_in_the_planned_payload(self):
        result = self.report(self.rows())
        self.assertFalse(result['preflight']['blocked'])
        state = {check['name']: check['state'] for check in result['preflight']['checks']}
        self.assertEqual(state['候选遗漏'], 'pass')
        self.assertEqual(state['敏感内容'], 'pass')
        self.assertEqual(state['单位不确定'], 'warn')

    def test_a_blocked_preflight_sends_nothing(self):
        with patch.object(model_analysis, 'inspect', return_value={'checks': [], 'blocked': True, 'sent_preview': []}), patch.object(model_runtime, 'infer', side_effect=lambda *a, **k: ({'work_items': []}, {})) as call:
            result = self.report(self.rows(), remote_authorized=True)
        stages = [c.args[1] for c in call.call_args_list if '候选' in c.args[1]]
        self.assertEqual(stages, [])
        self.assertIn('本地预检未通过，未发送', str(result['model_run']['failures']))

    def test_price_in_the_payload_blocks_the_send(self):
        items = [{'title': '甲', 'required': True, 'quantity': '1', 'cohorts': [{'name': '组', 'reliable': True, 'dimensions': {'名称': '组', '单位': '㎡'}, 'rows': [{'key': 'k', 'rate2': '7.89'}]}]}]
        planned = [{'title': '甲', 'groups': {'组'}, 'payload': {'候选': [{'规格': '价格7.89'}]}}]
        result = model_analysis.inspect('拆除', items, planned, '拆除', '')
        self.assertTrue(result['blocked'])

    def test_bare_m_after_a_number_is_questioned(self):
        self.assertIn('平方米还是米', model_analysis.unit_questions('约50m办公室装修恢复')[0])
        self.assertEqual(model_analysis.unit_questions('约50㎡办公室'), [])

    def test_status_ignores_groups_the_model_rejected(self):
        wide = {'dispersed': True, 'rejected': True}
        self.assertEqual(estimate.unpriced_status([wide, {'dispersed': False}]), 'limited')
        self.assertEqual(estimate.unpriced_status([wide]), 'unpriceable')

    def test_spec_note_applies_only_to_fixtures(self):
        result = self.report(self.rows())
        self.assertFalse(result['preflight']['blocked'])
        run = model_analysis.Run('拆除吊顶', False)
        item = {**result['work_items'][0]}
        self.assertEqual(run.plan_reviews([item], estimate.NO_SPEC, False)[0]['open_spec'], '')
        self.assertIn('规格档', run.plan_reviews([item], estimate.NO_SPEC, True)[0]['open_spec'])


class ComparabilityTests(SimpleTestCase):
    TEXT = '拆除原吊顶、重新安装石膏板吊顶，并完成乳胶漆修复'

    def tiers(self, rows):
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, self.TEXT, {})
        return result, {c['family']: c for item in result['work_items'] for c in item['cohorts']}

    def test_waterproof_board_is_auxiliary_for_an_ordinary_ceiling(self):
        rows = [price('提供及安装双层防水石膏板天花', rate, project=project, unit='㎡') for rate, project in ((193, 'A'), (205, 'B'), (210, 'C'))]
        result, groups = self.tiers(rows)
        cohort = groups['安装石膏板吊顶（防水型）']
        self.assertEqual((cohort['tier'], cohort['reliable']), ('auxiliary', True))
        self.assertIn('潮湿', cohort['tier_reason'])
        self.assertEqual(result['work_items'][1]['status'], 'auxiliary_only')
        self.assertEqual(result['adoption'][1]['rows'][0]['level'], '辅助参考')

    def test_waterproof_is_comparable_when_the_requirement_asks_for_it(self):
        step = {'action': '安装', 'label': '安装防水石膏板吊顶', 'objects': ['石膏板', '吊顶']}
        row = {'text': '双层防水石膏板天花'}
        self.assertEqual(evidence_groups.classify(step, row, '卫生间安装防水石膏板吊顶')[1], 'core')
        self.assertEqual(evidence_groups.classify(step, row, '办公室安装石膏板吊顶')[1], 'auxiliary')

    def test_new_coat_and_full_coat_are_not_called_repair(self):
        rows = [price('天棚喷刷涂料新做', 40, project='A', unit='㎡'), price('提供及安装白色乳胶漆在石膏板天花', 58, project='B', unit='㎡'), price('原顶乳胶漆', 72, project='C', unit='㎡')]
        _, groups = self.tiers(rows)
        self.assertEqual(groups['乳胶漆修复（新做）']['tier'], 'auxiliary')
        self.assertEqual(groups['乳胶漆修复（普通乳胶漆整面涂饰）']['tier'], 'auxiliary')
        self.assertEqual(groups['乳胶漆修复']['tier'], 'core')

    def test_demolition_with_lamps_and_pipes_is_kept_apart_by_line(self):
        rows = [price('吊顶拆除', 40, project='A', unit='㎡', spec='含灯具、配管配线等拆除'), price('石膏板吊顶拆除', 25, project='B', unit='㎡')]
        _, groups = self.tiers(rows)
        self.assertEqual(groups['拆除吊顶（含灯具配管）']['tier'], 'auxiliary')
        self.assertEqual(groups['拆除吊顶（石膏板）']['tier'], 'core')

    def test_uncertain_length_never_becomes_a_quantity(self):
        plan = model_analysis.clean_plan({'work_items': [{'title': '拆除', 'category': '拆除', 'quantity': '50', 'unit': '㎡'}]}, '约50m办公室拆除吊顶')
        self.assertEqual(plan['work_items'][0]['quantity'], '')
        rows = [price('石膏板吊顶拆除', rate, project=project, unit='㎡') for rate, project in ((30, 'A'), (35, 'B'), (42, 'C'))]
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, '约50m办公室拆除原吊顶', {})
        self.assertEqual(result['cost']['lines'], [])
        self.assertIn('工程量确认后', result['adoption'][0]['rows'][0]['amount'])


class CostBasisTests(SimpleTestCase):
    def test_every_subtotal_shows_its_formula_and_what_it_leaves_out(self):
        rows = ([price('提供LD05筒灯及附件', rate, project=project, spec='13W') for rate, project in ((350, 'A'), (372, 'B'), (380, 'C'))]
                + [price('提供LD04筒灯及附件', rate, project=project) for rate, project in ((300, 'A'), (325, 'B'), (330, 'C'))]
                + [price('提供人工安装筒灯（不含管线)', rate, project=project) for rate, project in ((60, 'A'), (75, 'B'), (125, 'C'))])
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, REQUIREMENT, {})
        scenario = result['cost']['scenarios'][0]
        self.assertEqual(scenario['subtotal_formula'], '50 × 325.00 + 50 × 75.00')
        self.assertEqual(scenario['subtotal_median'], '20000.00')
        self.assertTrue(estimate.recheck(result['cost']))
        text = ' '.join(result['cost_basis'])
        self.assertIn('彼此不相加', text)
        self.assertIn('未计入：拆除旧LED筒灯', text)
        self.assertIn('普通品牌替换不适用', ' '.join(result['conclusions']))
        self.assertIn('普通品牌替换不适用', scenario['condition'])


class OutdatedReportTests(Fixture):
    def report(self, estimate_part):
        payload = {'rows': [], 'estimate': estimate_part, 'search': {}, 'understanding_model': {}, 'missing': [], 'limitations': [], 'filters': {}}
        return CostAnalysisReport.objects.create(owner=self.actor, requirement=REQUIREMENT, payload=payload, snapshot_sha256=canonical_digest(payload))

    def test_a_report_from_old_rules_is_marked_and_left_unchanged(self):
        report = self.report({'work_items': []})
        digest = report.snapshot_sha256
        page = self.client.get(f'/analysis/reports/{report.pk}/').content.decode()
        self.assertIn('已过期', page)
        self.assertIn('不得用于预算', page)
        report.refresh_from_db()
        self.assertEqual(report.snapshot_sha256, digest)
        self.assertIn('已过期', self.client.get('/analysis/').content.decode())

    def test_a_current_report_is_not_marked(self):
        report = self.report({'work_items': [], 'engine': estimate.ENGINE_VERSION})
        self.assertNotIn('已过期', self.client.get(f'/analysis/reports/{report.pk}/').content.decode())

    def test_an_outdated_workbook_says_so_first(self):
        import io
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(services.report_workbook(self.report({'work_items': []}))))
        self.assertEqual(book.sheetnames[0], '已过期说明')


class SharedDescriptionTests(SimpleTestCase):
    def test_a_description_on_one_sheet_applies_to_the_same_priced_item(self):
        rows = [price('石膏板吊顶恢复', 321, project='A', unit='㎡', spec='双层石膏板吊顶恢复，刮腻子、刷涂料', row=5), price('石膏板吊顶恢复', 321, project='A', unit='㎡', row=9),
                price('石膏板吊顶', 125, project='B', unit='㎡'), price('石膏板吊顶', 185, project='C', unit='㎡'), price('石膏板吊顶', 205, project='D', unit='㎡')]
        rows[1]['sha'] = rows[0]['sha'] + 'x'
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            result = estimate.build(None, '重新安装石膏板吊顶', {})
        groups = {c['family']: c for c in result['work_items'][0]['cohorts']}
        self.assertEqual(groups['安装石膏板吊顶（含面层）']['records'], 2)
        self.assertEqual(groups['安装石膏板吊顶']['high'], '205.00')
        self.assertTrue(groups['安装石膏板吊顶']['reliable'])

    def test_special_coating_is_not_filed_as_waterproof_latex(self):
        step = {'action': '修复', 'label': '乳胶漆修复', 'objects': ['乳胶漆']}
        self.assertEqual(evidence_groups.classify(step, {'text': '耐水耐高温防水涂料'}, '乳胶漆修复')[0], '乳胶漆修复（特殊涂料）')


class NumberCheckTests(SimpleTestCase):
    def test_arithmetic_is_recomputed_and_inputs_must_be_known(self):
        from backend.analysis import model_numbers
        allowed = model_numbers.allowed_set(['325.00', '50'])
        checks, results = model_numbers.check_calculations([{'expression': '50 × 325', 'result': '16250'}, {'expression': '50*999', 'result': '49950'},
                                                            {'expression': '50*325', 'result': '17000'}, {'expression': '__import__("os")', 'result': '1'}], allowed)
        self.assertEqual([c['ok'] for c in checks], [True, False, False, False])
        self.assertIn(model_numbers.as_decimal('16250'), results)
        self.assertEqual(model_numbers.unverified('取 325 元，共 16250 元，约 9000 元', allowed | results), ['9000'])


class FullDataTests(SimpleTestCase):
    """Full-data mode: the model sees prices and sources, may promote, and may recommend a price."""
    TEXT = '办公室拆除原吊顶、重新安装石膏板吊顶'

    def rows(self):
        return ([price('提供及安装双层防水石膏板天花', rate, project=project, unit='㎡') for rate, project in ((193, 'A'), (205, 'B'), (210, 'C'))]
                + [price('石膏板吊顶拆除', 25, project='A', unit='㎡', supplier='某装饰公司')]
                + [price('石膏板吊顶拆除', rate, project=project, unit='㎡') for rate, project in ((26, 'B'), (27, 'C'))])

    def build(self, reply):
        with patch.object(estimate, 'pool', return_value=self.rows()), patch.object(estimate, 'read_sources'), \
                patch.object(model_runtime, 'infer', side_effect=reply) as call:
            return estimate.build(None, self.TEXT, {}, remote_authorized=True), call

    def reply(self, pick=None, narrative=None):
        def answer(system, payload, **kwargs):
            if '分项事实' in payload:
                return narrative or {'overview': '办公室吊顶恢复。', 'conclusion': '拆除取 26.00 元/㎡。', 'calculations': []}, {'model': 'TEST', 'elapsed_seconds': 1}
            if '候选' in payload:
                reviews = [{'id': c['id'], 'class': '可比', 'reason': '石膏板吊顶，范围一致'} for c in payload['候选'] if 'id' in c]
                chosen = pick(payload) if pick else None
                return {'reviews': reviews, 'analysis': '工艺一致', 'recommendation': chosen}, {'model': 'TEST', 'elapsed_seconds': 1}
            return {'work_items': [{'title': '拆除吊顶', 'category': '拆除'}]}, {'model': 'TEST', 'elapsed_seconds': 1}
        return answer

    def test_the_model_receives_prices_projects_and_sources(self):
        _, call = self.build(self.reply())
        sent = str([c.args[1] for c in call.call_args_list])
        for word in ('25.00', '210.00', '某装饰公司', '清单.xlsx', self.TEXT):
            self.assertIn(word, sent)

    def test_the_model_can_promote_a_rule_auxiliary_group(self):
        result, _ = self.build(self.reply())
        install = result['work_items'][1]
        group = install['cohorts'][0]
        self.assertTrue(group['promoted'])
        self.assertIn('模型判定可比', group['tier_reason'])
        self.assertIn('规则初判', group['tier_reason'])
        self.assertEqual(install['status'], 'unit_only')
        self.assertEqual(result['adoption'][1]['rows'][0]['level'], '可采用')

    def test_a_recommended_price_must_be_a_real_statistic(self):
        def real(payload):
            return {'id': 'E1', 'basis': 'median', 'price': '26', 'reason': '三个项目价格集中'} if payload['分项'] == '拆除吊顶' else None
        result, _ = self.build(self.reply(real))
        self.assertEqual(result['work_items'][0]['model_pick']['price'], '26.00')
        self.assertNotIn('未满足统计条件', result['work_items'][0]['model_pick']['reason'])
        self.assertEqual(result['adoption'][0]['rows'][0]['level'], '模型建议')

        def invented(payload):
            return {'id': 'E1', 'basis': 'median', 'price': '30', 'reason': '经验'}
        result, _ = self.build(self.reply(invented))
        self.assertNotIn('model_pick', result['work_items'][0])

    def test_text_with_an_untraceable_number_is_dropped_by_section(self):
        narrative = {'overview': '办公室吊顶恢复。', 'comparison': '拆除三个价格 25.00 至 27.00，差 2 元。',
                     'conclusion': '拆除约 30 元/㎡。', 'calculations': [{'expression': '27 - 25', 'result': '2'}]}
        result, _ = self.build(self.reply(narrative=narrative))
        self.assertIn('25.00', result['narrative']['comparison'])
        self.assertEqual(result['narrative']['conclusion'], '')
        self.assertIn('conclusion', result['narrative']['dropped'])

    def test_preflight_describes_the_full_send_without_blocking(self):
        result, _ = self.build(self.reply())
        states = {c['name']: c['state'] for c in result['preflight']['checks']}
        self.assertEqual(states['外发内容'], 'pass')
        self.assertFalse(result['preflight']['blocked'])


class QuestionTests(Fixture):
    def report(self):
        rows = [price('石膏板吊顶拆除', rate, project=project, unit='㎡') for rate, project in ((25, 'A'), (26, 'B'), (27, 'C'))]
        with patch.object(estimate, 'pool', return_value=rows), patch.object(estimate, 'read_sources'):
            breakdown = estimate.build(self.actor, '拆除原吊顶', {})
        breakdown['evidence'] = []
        payload = {'rows': [], 'estimate': breakdown, 'search': {}, 'understanding_model': {}, 'missing': [], 'limitations': [], 'filters': {}}
        return CostAnalysisReport.objects.create(owner=self.actor, requirement='拆除原吊顶', payload=payload, snapshot_sha256=canonical_digest(payload))

    def test_an_answer_cites_sources_and_flags_untraceable_numbers(self):
        report = self.report()
        reply = {'answer': '建议取中位 26.00 元/㎡[R2]，三个价格差 2 元；若含外运约 35 元。', 'citations': ['R2', 'R99'],
                 'calculations': [{'expression': '27-25', 'result': '2'}]}
        with patch.object(model_runtime, 'infer', return_value=(reply, {'model': 'TEST', 'elapsed_seconds': 3})) as call:
            response = self.client.post(f'/analysis/reports/{report.pk}/ask/', {'question': '拆除取多少合适？'})
        self.assertEqual(response.status_code, 302)
        sent = call.call_args.args[1]
        self.assertIn('26.00', str(sent['报告']))
        page = self.client.get(f'/analysis/reports/{report.pk}/').content.decode()
        self.assertIn('建议取中位 26.00', page)
        self.assertIn('以下数字未能与报告证据', page)
        self.assertIn('35', page)
        self.assertIn('R2 石膏板吊顶拆除', page)
        self.assertNotIn('R99', page.split('引用：')[1][:200] if '引用：' in page else '')
        from backend.core.models import AuditEvent
        self.assertTrue(AuditEvent.objects.filter(operation='analysis.question').exists())

    def test_a_short_question_is_refused_without_a_call(self):
        report = self.report()
        with patch.object(model_runtime, 'infer') as call:
            self.client.post(f'/analysis/reports/{report.pk}/ask/', {'question': '?'})
        call.assert_not_called()
        self.assertIn('请输入', self.client.get(f'/analysis/reports/{report.pk}/').content.decode())

    def test_a_result_written_with_its_unit_and_note_is_still_checked(self):
        from backend.analysis import model_numbers
        allowed = model_numbers.allowed_set(['50', '26.02', '155.00'])
        checks, results = model_numbers.check_calculations([
            {'expression': '50 × 26.02', 'result': '1301.00 元（拆除吊顶）'},
            {'expression': '1301.00 + 7750.00', 'result': '9051.00 元'},
            {'expression': '50 × 155.00 元/㎡', 'result': '7750 元'}], allowed)
        self.assertEqual([c['ok'] for c in checks], [True, False, True])

    def test_an_open_quantity_formula_is_a_method_not_an_error(self):
        from backend.analysis import model_numbers
        checks, _ = model_numbers.check_calculations([{'expression': '拆除金额 = Q拆 × 26.02', 'result': 'Q拆待确认，金额不计算'}], model_numbers.allowed_set(['26.02']))
        self.assertIsNone(checks[0]['ok'])

    def test_a_large_table_is_shrunk_without_losing_usable_groups(self):
        def group(i, usable):
            return {'id': f'E{i}', '类型': '价格分组', '满足统计条件': usable, '样本': [{'x': 'y' * 400} for _ in range(5)]}
        shown = [group(i, i <= 3) for i in range(1, 21)]
        mapping = {f'E{i}': f'g{i}' for i in range(1, 21)}
        groups = [{'name': f'g{i}'} for i in range(1, 21)]
        shown, mapping, groups = model_analysis.fit_payload(shown, mapping, groups)
        self.assertLessEqual(len(str(shown)), model_analysis.REVIEW_PAYLOAD_TARGET)
        self.assertTrue({'E1', 'E2', 'E3'} <= set(mapping))
        self.assertEqual(set(mapping), {entry['id'] for entry in shown})

    def test_a_gateway_timeout_is_retried_once(self):
        calls = []

        def flaky(system, payload, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise ValidationError('指定DeepSeek服务连接失败或返回内容不符合约定（HTTP 504）')
            return {'ok': True}, {'model': 'TEST', 'elapsed_seconds': 1}
        run = model_analysis.Run('拆除吊顶', True)
        with patch.object(model_runtime, 'infer', side_effect=flaky):
            self.assertEqual(run.call('测试', 's', {}, 100), {'ok': True})
        self.assertEqual(len(calls), 2)

    def test_arithmetic_brackets_survive_note_removal(self):
        from backend.analysis import model_numbers
        checks, _ = model_numbers.check_calculations([{'expression': '50 × (18.00 + 57.33)（低端）', 'result': '3766.50 元'}], model_numbers.allowed_set(['50', '18.00', '57.33']))
        self.assertTrue(checks[0]['ok'])

