"""Pricing acceptance: tax basis of unit prices, fee scope, states, rounding parity, permissions, old quotes."""
import io
import random
import tempfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from openpyxl import Workbook, load_workbook

from backend.quotation import fee_calibration as fc
from backend.quotation import price_basis as pb
from backend.quotation import services as quotes
from backend.quotation.export import export_quote
from backend.quotation.models import FeeSample
from tests.workbench.test_fee_calibration import sample


class PriceBasisTests(TestCase):
    def test_header_wording(self):
        self.assertEqual(pb.classify('含税单价（元）'), ('inclusive', 'unknown'))
        self.assertEqual(pb.classify('单价(元)/含税 UnitPrice(yuan)'), ('inclusive', 'unknown'))
        self.assertEqual(pb.classify('除税综合单价(元）'), ('exclusive', 'comprehensive'))
        # "含税金外所有取费" means everything except tax: exclusive, and all other fees already inside.
        self.assertEqual(pb.classify('综合单价（含税金外所有取费）'), ('exclusive', 'all_fees'))
        self.assertEqual(pb.classify('单价（元）', '报价单 除税单价 合价'), ('exclusive', 'unknown'))
        self.assertEqual(pb.classify('单价（元）', '含税合价 不含税单价'), ('unknown', 'unknown'))   # conflicting title
        self.assertEqual(pb.classify('综合单价(元/m²)'), ('unknown', 'comprehensive'))

    def test_header_read_from_workbook_and_hash_checked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '报价单.xlsx'
            wb = Workbook(); ws = wb.active; ws.title = '报价'
            ws.append(['A座净化设备维修工程报价单']); ws.append(['序号', '名称', '单位', '数量', '含税单价（元）', '含税合价（元）'])
            ws.append([1, '绝缘板', '块', 8, 195, 1560]); wb.save(path)
            import hashlib
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            pb.sheet_cells.cache_clear()
            self.assertEqual(pb.header_basis(sha, '报价', 3, str(path))[:2], ('inclusive', 'unknown'))
            self.assertEqual(pb.header_basis('0' * 64, '报价', 3, str(path))[0], 'unknown')        # changed file fails closed
            pb.sheet_cells.cache_clear()


def basis_by_name(data):
    name = data.get('name', '')
    if name.startswith('含税'):
        return {'tax': 'inclusive', 'scope': 'unknown', 'origin': '原件表头', 'header': '含税单价'}
    if name.startswith('全费用'):
        return {'tax': 'exclusive', 'scope': 'all_fees', 'origin': '原件表头', 'header': '综合单价（含税金外所有取费）'}
    return {'tax': 'unknown', 'scope': 'unknown', 'origin': '原件表头', 'header': '单价（元）'}


@override_settings(WORKBENCH_MODE='registry')
class PricingAcceptanceTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        options = override_settings(WORKBENCH_ROOT=Path(tmp.name)); options.enable(); self.addCleanup(options.disable)
        self.actor = get_user_model().objects.create_superuser('fee-acc', password='fixture-12345')
        self.quote = quotes.create(self.actor, '混合口径报价')
        version = 1
        for name, price in (('含税设备', '1000'), ('全费用标识', '2000'), ('普通子目', '7000')):
            quotes.manual_add(self.actor, self.quote.pk, version, name=name, specification='', unit='项',
                              unit_price=price, quantity='1', discipline='decoration')
            version += 1
        self.version = version
        patcher = mock.patch('backend.quotation.price_basis.line_basis', side_effect=basis_by_name)
        patcher.start(); self.addCleanup(patcher.stop)

    def configure(self, **kw):
        values = dict(tax_basis='unset', tax_rate='', measures_amount='', notes='')
        values.update(kw)
        quotes.configure(self.actor, self.quote.pk, self.version, **values); self.version += 1
        self.quote.refresh_from_db()
        return quotes.pricing_summary(self.quote)

    def test_mixed_tax_basis_and_fee_scope_are_not_charged_twice(self):
        p = self.configure(safety_rate='5', other_measures_rate='5', tax_method='general'); e = p['estimate']
        # 措施/规费 base excludes the all-fee line: 10000 - 2000 = 8000 -> measures 400 + 400
        self.assertEqual((e['fee_base'], e['safety'], e['measures']), ('8000.00', '400.00', '800.00'))
        # tax base excludes the tax-inclusive line: 10000 - 1000 + 800 = 9800 -> 882.00
        self.assertEqual((e['tax'], p['total']), ('882.00', '11682.00'))
        self.assertEqual(e['basis_check']['unknown'], (1, '7000.00'))
        self.assertEqual(e['basis_check']['unknown_tax_risk'], '630.00')
        kinds = {c['kind'] for c in e['source_checks']}
        self.assertEqual(kinds, {'inclusive', 'all_fees', 'unknown'})

    def test_source_quotation_structure_is_reported(self):
        line = self.quote.lines.get(reference_snapshot__name='普通子目')
        line.reference_snapshot = {**line.reference_snapshot, 'reference_evidence': {'sha': 'c' * 64}}; line.save()
        sample('旧格式', 100000, 10000, 5000, sha='c' * 64, fees=6000)
        checks = {c['kind']: c for c in quotes.pricing_summary(self.quote)['estimate']['source_checks']}
        self.assertEqual(checks['legacy_fees']['amount'], '7000.00')

    def test_three_states_are_kept_apart(self):
        for i in range(3):
            sample(f'样本{i}', 100000, 10000, 6000)
        e = quotes.pricing_summary(self.quote)['estimate']
        self.assertEqual((e['states']['safety'], e['overall_state']), ('recommended', 'estimated'))
        # Adopting the recommendation and choosing a tax method = confirmed parameters, never "checked against rules".
        rec = fc.calibrate(self.quote, quotes.summary(self.quote))['recommended']
        e = self.configure(safety_rate=str(rec['safety_rate']), other_measures_rate=str(rec['other_measures_rate']),
                           tax_method='general')['estimate']
        self.assertEqual(e['overall_state'], 'confirmed'); self.assertEqual(e['states']['safety'], 'confirmed')
        self.assertEqual(e['regulation_pending'], ['安全文明施工费', '规费及农民工工伤保险费', '税金'])
        regulation = {'safety': '按规定费率核定', 'fees': '规费含于综合单价', 'tax': '一般计税9%'}
        e = self.configure(safety_rate='6', other_measures_rate='4', tax_method='general', regulation=regulation)['estimate']
        self.assertEqual(e['overall_state'], 'regulation_checked')
        record = self.quote.pricing_options['regulation']['safety']
        self.assertEqual(record['by'], 'fee-acc')
        # Changing the checked amount makes the check stale instead of silently carrying it over.
        e = self.configure(safety_rate='7', other_measures_rate='4', tax_method='general', regulation=regulation)['estimate']
        self.assertEqual(e['states']['safety'], 'regulation_checked')     # re-saved with the statement: re-checked now
        e = self.configure(safety_rate='8', other_measures_rate='4', tax_method='general',
                           regulation={'fees': '规费含于综合单价', 'tax': '一般计税9%'})['estimate']
        self.assertEqual(e['states']['safety'], 'confirmed'); self.assertEqual(e['overall_state'], 'confirmed')
        self.quote.pricing_options['regulation']['tax']['value'] = 'tampered'
        self.quote.save()
        self.assertEqual(quotes.pricing_summary(self.quote)['estimate']['states']['tax'], 'stale')

    def test_regulated_safety_amount_overrides_estimate(self):
        e = self.configure(safety_amount='512.34', other_measures_rate='5', tax_method='general')['estimate']
        self.assertEqual((e['safety'], e['measures'], e['safety_fixed']), ('512.34', '912.34', True))

    def test_export_states_checks_and_formulas(self):
        self.configure(safety_rate='5', other_measures_rate='5', tax_method='general')
        book = load_workbook(io.BytesIO(export_quote(self.quote)), data_only=False)
        rows = {r[0].value: r for r in book['工程报价书'].rows}
        self.assertIn('尚未按计价规定核对', rows['报价状态'][1].value)
        self.assertEqual(rows['措施费、规费计取基数'][7].value, 8000.0)
        sheet = book['编辑后重算']
        self.assertEqual(sheet['B4'].value, '=ROUND((B3-B12)*5.0/100,2)'); self.assertEqual(sheet['B12'].value, 2000.0)
        self.assertEqual(sheet['B9'].value, 1000.0)
        checks = [r[1].value for r in book['工程报价书'].rows if r[0].value == '计价口径核查']
        self.assertTrue(any('潜在多计税金 630.00' in c for c in checks))


class RoundingParityTests(TestCase):
    """Server Decimal half-up vs. Excel ROUND on the exported formulas (Excel rounds its double to 15 digits first)."""

    def excel_round(self, value):
        return Decimal(format(value, '.15g')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def test_fee_formulas_match_excel_round(self):
        rng = random.Random(20261114)
        for _ in range(20000):
            base = Decimal(rng.randint(1, 5_000_000_00)) / 100
            rate = Decimal(rng.randint(1, 3000)) / 100
            server = (base * rate / 100).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            self.assertEqual(server, self.excel_round(float(base) * float(rate) / 100), (base, rate))


@override_settings(WORKBENCH_MODE='registry', DOCUMENT_PERMISSIONS_ENABLED=True)
class PermissionAcceptanceTests(TestCase):
    def test_reader_without_grants_sees_and_exports_no_sample(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        options = override_settings(WORKBENCH_ROOT=Path(tmp.name)); options.enable(); self.addCleanup(options.disable)
        reader = get_user_model().objects.create_user('fee-reader2', password='fixture-12345')
        for i in range(3):
            sample(f'受控样本{i}', 100000, 10000, 6000)
        self.assertEqual(fc.exportable(reader, list(FeeSample.objects.all())), set())
        quote = quotes.create(reader, '读者报价')
        quotes.manual_add(reader, quote.pk, 1, name='子目', specification='', unit='项', unit_price='100', quantity='1', discipline='decoration')
        quote.refresh_from_db()
        book = load_workbook(io.BytesIO(export_quote(quote)), data_only=False)
        text = ' '.join(str(c.value) for r in book['费用测算依据'].rows for c in r if c.value)
        self.assertNotIn('受控样本', text)
        self.client.force_login(reader)
        page = self.client.get(f'/quotations/{quote.pk}/options/').content.decode()
        self.assertNotIn('受控样本', page)


@override_settings(WORKBENCH_MODE='registry')
class OldQuoteCompatibilityTests(TestCase):
    def test_options_saved_before_this_release_keep_their_total(self):
        actor = get_user_model().objects.create_user('fee-old', password='fixture-12345')
        quote = quotes.create(actor, '旧报价')
        quotes.manual_add(actor, quote.pk, 1, name='手工清单', specification='', unit='m2', unit_price='12.34', quantity='4.5', discipline='hvac')
        quote.refresh_from_db()
        for options, total in (({'tax_basis': 'add', 'tax_rate': '6', 'measures_amount': '0', 'notes': ''}, '58.86'),
                               ({'tax_basis': 'included', 'tax_rate': '', 'measures_amount': '10', 'notes': ''}, '65.53'),
                               ({'tax_basis': 'add', 'tax_rate': '9', 'measures_amount': '', 'measures_rate': '5', 'notes': ''}, '63.56')):
            quote.pricing_options = options; quote.save()
            self.assertEqual(quotes.pricing_summary(quote)['total'], total, options)
        quote.pricing_options = {}; quote.save()
        self.assertIsNone(quotes.pricing_summary(quote)['total'])
