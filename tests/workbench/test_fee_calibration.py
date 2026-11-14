"""Fee calibration: extraction from real-format summaries, recommendation rules, pricing, page and export."""
import io
import tempfile
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from openpyxl import Workbook, load_workbook

from backend.quotation import fee_calibration as fc
from backend.quotation import fee_samples as fs
from backend.quotation import services as quotes
from backend.quotation.export import export_quote
from backend.quotation.models import FeeSample

STANDARD = [
    ['工程项目投标报价汇总表'],
    ['工程名称：融科资讯中心C座茶水间改造工程', None, '第 1 页  共 1 页'],
    ['序号', '项目名称', '金额（元）', '其中：', None],
    [None, None, None, '暂估价（元）', '建筑垃圾运输处置费（元）'],
    ['1', '分部分项工程', 45947, None, 383],
    ['1.1', '单项工程', 45947, None, 383],
    ['2', '措施项目', 4240, None, 229],
    ['2.1', '其中：安全文明施工费', 1841, None, None],
    ['2.2', '其中：施工垃圾场外运输和消纳费', 229, None, 229],
    ['3', '其他项目', None],
    ['3.1', '其中：暂列金额（不包括计日工）', None],
    ['4', '规费', 2664],
    ['4.1', '其中：农民工工伤保险', None],
    ['5', '税金', 4757],
    ['投标报价合计=1+2+3+4+5', None, 57608, None, 612],
]
SIMPLE = [
    ['C座西侧反射池防水维修工程报价单'],
    ['序号', '项目描述', '单位', '数量', '除税单价（元）', '合价（元）', '备注'],
    ['一、分部分项工程费用'],
    [1, '拆除原防水层', '㎡', 215, 12, 2580, None],
    [10, '分部分项工程费用小计', '元', None, None, 41850.3, None],
    ['二、措施费用'],
    [1, '安全文明施工费', '元', None, None, 240, None],
    [4, '措施费小计', '元', None, None, 2240, None],
    ['四', '企业管理费、利润等（元）', None, 0.02, None, 881.806, None],
    ['五', '税金（元）', None, 0.09, None, 3968.127, None],
    ['六', '总价（元）', None, None, None, 48940.233, None],
]


class ExtractionTests(TestCase):
    def test_standard_summary_with_fees_row(self):
        out = fs.extract_summary(STANDARD)
        self.assertEqual(out['amounts']['part'], '45947.00'); self.assertEqual(out['amounts']['measures'], '4240.00')
        self.assertEqual(out['amounts']['safety'], '1841.00'); self.assertEqual(out['amounts']['fees'], '2664.00')
        self.assertEqual(out['amounts']['total'], '57608.00'); self.assertEqual(out['format'], 'legacy_fees')
        self.assertEqual(out['tax_method'], 'general'); self.assertEqual(out['cells']['safety']['row'], 8)

    def test_simple_quotation_sheet(self):
        out = fs.extract_summary(SIMPLE)
        self.assertEqual(out['amounts']['part'], '41850.30'); self.assertEqual(out['amounts']['measures'], '2240.00')
        self.assertEqual(out['amounts']['management_profit'], '881.81'); self.assertEqual(out['format'], 'simple')

    def test_unbalanced_or_incomplete_tables_are_rejected(self):
        broken = [list(r) for r in STANDARD]; broken[-1][2] = 99999
        self.assertIsNone(fs.extract_summary(broken))
        self.assertIsNone(fs.extract_summary([r for r in STANDARD if r and r[1:2] != ['税金']]))
        self.assertIsNone(fs.extract_summary([['工程量清单'], ['序号', '项目名称', '单位', '工程量']]))

    def test_categories_follow_the_trade(self):
        self.assertEqual(fs.category_of('B座卫生间增加插座工程'), 'electrical')
        self.assertEqual(fs.category_of('C座南11层公共走道，北17卫生间装修消防工程'), 'plumbing')
        self.assertEqual(fs.category_of('C座南楼货梯空调腐蚀管道更换工程'), 'hvac')
        self.assertEqual(fs.category_of('A座3层装修升级改造工程'), 'decoration')
        self.assertEqual(fs.category_of('A座9层南翼地面剔凿工程'), 'demolition')

    def test_tax_method_is_classified_not_averaged(self):
        self.assertEqual(fs.classify_tax(Decimal('0.0900')), 'general')
        self.assertEqual(fs.classify_tax(Decimal('0.0300')), 'simplified')
        self.assertEqual(fs.classify_tax(Decimal('0.0700')), 'unclassified')

    def test_build_command_reads_workbooks_and_links_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ('合同', '结算'):
                (root / folder).mkdir()
                wb = Workbook(); ws = wb.active; ws.title = '4.4 工程项目投标报价汇总表'
                for row in STANDARD: ws.append(row)
                wb.save(root / folder / '茶水间改造.xlsx')
            call_command('build_fee_samples', root=str(root), stdout=io.StringIO())
        self.assertEqual(FeeSample.objects.count(), 2)
        primary = FeeSample.objects.get(duplicate_of__isnull=True)
        self.assertEqual(primary.stage, 'contract'); self.assertEqual(primary.category, 'decoration')
        self.assertEqual(FeeSample.objects.get(duplicate_of=primary).stage, 'settlement')


def sample(project, part, measures, safety=None, tax_method='general', category='decoration', path=None, sha='a' * 64, fees=None):
    amounts = {'part': str(part), 'measures': str(measures), 'tax': '0', 'total': str(part)}
    if safety is not None:
        amounts['safety'] = str(safety)
    if fees is not None:
        amounts['fees'] = str(fees)
    return FeeSample.objects.create(original_path='D:/src/' + (path or project) + '.xlsx', relative_path=(path or project) + '.xlsx',
        source_sha256=sha, sheet='汇总', header_row=3, project=project, category=category, stage='contract',
        table_format='standard', amounts=amounts, cells={'measures': {'row': 6}}, tax_method=tax_method,
        content_key=project, extractor_version=fs.EXTRACTOR_VERSION)


@override_settings(WORKBENCH_MODE='registry')
class CalibrationTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        options = override_settings(WORKBENCH_ROOT=Path(tmp.name)); options.enable(); self.addCleanup(options.disable)
        self.actor = get_user_model().objects.create_superuser('fee-admin', password='fixture-12345')
        self.quote = quotes.create(self.actor, '卫生间装修改造')
        quotes.manual_add(self.actor, self.quote.pk, 1, name='墙面瓷砖', specification='', unit='m2',
                          unit_price='1000', quantity='100', discipline='decoration')    # 分部分项 100000
        self.quote.refresh_from_db()

    def calibrate(self, **kw):
        self.quote.refresh_from_db()
        return fc.calibrate(self.quote, quotes.summary(self.quote), **kw)

    def test_too_few_samples_gives_no_recommendation(self):
        sample('甲', 100000, 10000, 6000); sample('乙', 120000, 12000, 6000)
        c = self.calibrate()
        self.assertIsNone(c['recommended']); self.assertEqual(c['credibility'], 'none')
        self.assertTrue(any('不推荐措施费率' in w for w in c['warnings']))
        pricing = quotes.pricing_summary(self.quote)
        self.assertEqual(pricing['estimate']['measures_source'], 'default')
        self.assertIn('缺少可靠历史样本', pricing['estimate']['measures_note'])

    def test_median_recommendation_split_into_safety_and_other(self):
        for i, (m, s) in enumerate([(10000, 6000), (11000, 6000), (12000, 7000), (9000, 5000)]):
            sample(f'样本{i}', 100000, m, s)
        sample('零措施', 100000, 0); sample('电气', 100000, 50000, 1000, category='electrical')
        c = self.calibrate()
        self.assertEqual(c['used_count'], 4)
        self.assertEqual(c['recommended']['safety_rate'], Decimal('6.00'))
        self.assertEqual(c['recommended']['other_measures_rate'], Decimal('4.50'))
        rows = {r['project']: r for r in fc.sample_rows(c)}
        self.assertIn('措施费为0，不参与', rows['零措施']['flags']); self.assertFalse(rows['电气']['used'])
        e = quotes.pricing_summary(self.quote)['estimate']
        self.assertEqual((e['measures_source'], e['safety'], e['other_measures'], e['measures']), ('recommended', '6000.00', '4500.00', '10500.00'))
        # 100000 + 10500 = 110500, 一般计税 9% = 9945.00 (estimate until the user confirms)
        self.assertEqual((e['tax'], e['total'], e['estimated']), ('9945.00', '120445.00', True))

    def test_outliers_flagged_only_with_enough_samples(self):
        for i in range(8):
            sample(f'常规{i}', 100000, 10000 + i * 100, 5000)
        sample('离群', 100000, 90000, 5000)
        c = self.calibrate()
        rows = {r['project']: r for r in fc.sample_rows(c)}
        self.assertIn('离群，不参与', rows['离群']['flags']); self.assertEqual(c['used_count'], 8)

    def test_same_source_samples_come_first(self):
        for i in range(4):
            sample(f'同类{i}', 100000, 10000, 5000)
        sample('同源', 100000, 20000, 8000, sha='b' * 64)
        line = self.quote.lines.get(); line.reference_snapshot = {**line.reference_snapshot, 'reference_evidence': {'sha': 'b' * 64}}; line.save()
        c = self.calibrate()
        self.assertEqual(fc.sample_rows(c)[0]['project'], '同源'); self.assertEqual(fc.sample_rows(c)[0]['tier'], '同源')

    def test_category_override_changes_the_comparables(self):
        for i in range(3):
            sample(f'空调{i}', 100000, 5000, 2000, category='hvac')
        self.assertIsNone(self.calibrate()['recommended'])
        self.assertEqual(self.calibrate(category='hvac')['recommended']['measures_rate'], Decimal('5.00'))

    @override_settings(DOCUMENT_PERMISSIONS_ENABLED=True)
    def test_samples_respect_document_permissions(self):
        reader = get_user_model().objects.create_user('fee-reader', password='fixture-12345')
        for i in range(3):
            sample(f'样本{i}', 100000, 10000, 5000)
        self.assertEqual(fc.calibrate(self.quote, quotes.summary(self.quote), user=reader)['samples'], [])
        self.assertEqual(len(fc.calibrate(self.quote, quotes.summary(self.quote), user=self.actor)['samples']), 3)

    def test_confirmed_rates_and_tax_methods(self):
        quotes.configure(self.actor, self.quote.pk, 2, tax_basis='unset', tax_rate='', measures_amount='', notes='',
                         safety_rate='6', other_measures_rate='4', other_items_amount='1000', tax_method='simplified')
        self.quote.refresh_from_db(); p = quotes.pricing_summary(self.quote); e = p['estimate']
        # 100000 + 6000 + 4000 + 1000 = 111000; 简易计税 3% = 3330
        self.assertTrue(p['ready']); self.assertEqual((e['tax'], p['total']), ('3330.00', '114330.00'))
        self.assertEqual(self.quote.pricing_options['tax_rate'], '3')
        quotes.configure(self.actor, self.quote.pk, 3, tax_basis='unset', tax_rate='', measures_amount='', notes='',
                         safety_rate='6', other_measures_rate='4', tax_method='included')
        self.quote.refresh_from_db(); self.assertEqual(quotes.pricing_summary(self.quote)['total'], '110000.00')
        with self.assertRaises(Exception):
            quotes.configure(self.actor, self.quote.pk, 4, tax_basis='unset', tax_rate='', measures_amount='', notes='', tax_method='average')

    def test_page_shows_recommendation_samples_and_saves(self):
        for i in range(3):
            sample(f'样本{i}', 100000, 10000, 6000)
        self.client.force_login(self.actor)
        page = self.client.get(f'/quotations/{self.quote.pk}/options/').content.decode()
        for text in ('费用测算', '推荐费率', '安全文明施工费 <b>6.00%</b>', '样本0', '测算依据', '不可竞争费用', 'fee-data'):
            self.assertIn(text, page)
        self.assertEqual(self.client.get('/assets/fee-calculator.js').status_code, 200)
        response = self.client.post(f'/quotations/{self.quote.pk}/options/', {'version': '2', 'safety_rate': '6', 'other_measures_rate': '4',
            'tax_method': 'general', 'fee_category': '', 'notes': ''})
        self.assertEqual(response.status_code, 302)
        self.quote.refresh_from_db(); self.assertEqual(quotes.pricing_summary(self.quote)['total'], '119900.00')
        detail = self.client.get(f'/quotations/{self.quote.pk}/').content.decode()
        self.assertIn('其中：安全文明施工费', detail); self.assertIn('119900.00', detail); self.assertIn('费用测算：查看样本、调整费率', detail)

    def test_export_contains_breakdown_formulas_and_basis_sheet(self):
        for i in range(3):
            sample(f'样本{i}', 100000, 10000, 6000)
        book = load_workbook(io.BytesIO(export_quote(self.quote)), data_only=False)
        values = {row[0].value: row[7].value for row in book['工程报价书'].rows if len(row) >= 8}
        self.assertEqual(values['其中：安全文明施工费'], 6000.0); self.assertEqual(values['报价总价（估算）'], 119900.0)
        sheet = book['编辑后重算']
        self.assertEqual(sheet['B4'].value, '=ROUND((B3-B12)*6.0/100,2)'); self.assertEqual(sheet['B5'].value, '=ROUND((B3-B12)*4.0/100,2)')
        basis = [[c.value for c in r] for r in book['费用测算依据'].rows]
        self.assertTrue(any(r[0] == '样本0' and r[8] == '参与' for r in basis))
        self.assertTrue(any(r[0] == '推荐措施费率' and '6.00%' in r[1] for r in basis))
