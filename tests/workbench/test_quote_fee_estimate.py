"""Quote summary estimates fees and tax from default rates until the quote states its own."""
import io
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from openpyxl import load_workbook

from backend.core.models import SystemConfiguration
from backend.quotation import services as quotes
from backend.quotation.export import export_quote
from backend.workbench.integration_admin_views import fee_rates


@override_settings(WORKBENCH_MODE='registry')
class QuoteFeeEstimateTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        options = override_settings(WORKBENCH_ROOT=Path(tmp.name)); options.enable(); self.addCleanup(options.disable)
        self.actor = get_user_model().objects.create_user('fee-owner', password='fixture-12345')
        self.quote = quotes.create(self.actor, '取费估算')
        quotes.manual_add(self.actor, self.quote.pk, 1, name='吊顶', specification='石膏板', unit='m2',
                          unit_price='20', quantity='5', discipline='decoration')
        self.quote.refresh_from_db()

    def pricing(self):
        self.quote.refresh_from_db()
        return quotes.pricing_summary(self.quote)

    def test_unset_quote_gets_default_estimate_but_no_formal_total(self):
        p = self.pricing(); e = p['estimate']
        self.assertEqual((e['base'], e['measures'], e['fees'], e['tax'], e['total']), ('100.00', '5.00', '0.00', '9.45', '114.45'))
        self.assertTrue(e['estimated']); self.assertFalse(e['partial'])
        self.assertIsNone(p['total']); self.assertFalse(p['ready'])

    def test_admin_default_rates_are_used(self):
        SystemConfiguration.objects.create(key='workbench', values={'quote_measures_rate': '3', 'quote_fees_rate': '2', 'quote_vat_rate': '3'})
        e = self.pricing()['estimate']
        # 100 + 3 + 2 = 105, tax 3% = 3.15
        self.assertEqual((e['measures'], e['fees'], e['tax'], e['total']), ('3.00', '2.00', '3.15', '108.15'))

    def test_explicit_settings_make_the_total_formal(self):
        quotes.configure(self.actor, self.quote.pk, 2, tax_basis='add', tax_rate='9', measures_amount='',
                         measures_rate='4', fees_rate='1', notes='')
        p = self.pricing(); e = p['estimate']
        # 100 + 4 + 1 = 105, tax 9% = 9.45
        self.assertTrue(p['ready']); self.assertFalse(e['estimated'])
        self.assertEqual(p['total'], '114.45'); self.assertEqual(e['total'], p['total'])
        self.assertEqual(p['measures'], '4.00')

    def test_tax_inclusive_basis_and_lines_are_not_taxed_twice(self):
        quotes.configure(self.actor, self.quote.pk, 2, tax_basis='included', tax_rate='', measures_amount='0', notes='')
        p = self.pricing()
        self.assertEqual(p['estimate']['tax'], '0.00'); self.assertEqual(p['total'], '100.00')
        quotes.configure(self.actor, self.quote.pk, 3, tax_basis='unset', tax_rate='', measures_amount='0', notes='')
        line = self.quote.lines.get(); line.reference_snapshot = {**line.reference_snapshot, 'tax_basis': 'included'}; line.save()
        e = self.pricing()['estimate']
        self.assertEqual(e['tax'], '0.00'); self.assertEqual(e['tax_exempt'], '100.00')

    def test_incomplete_bill_estimates_filled_lines_only(self):
        quotes.manual_add(self.actor, self.quote.pk, 2, name='风机盘管', specification='', unit='台',
                          unit_price='300', quantity='', discipline='hvac')
        p = self.pricing()
        self.assertTrue(p['estimate']['partial']); self.assertEqual(p['estimate']['base'], '100.00')
        self.assertIsNone(p['total'])

    def test_detail_page_and_export_show_breakdown(self):
        self.client.force_login(self.actor)
        page = self.client.get(f'/quotations/{self.quote.pk}/').content.decode()
        self.assertIn('报价总价（估算）', page); self.assertIn('114.45', page); self.assertIn('暂按系统默认费率 5% 估算', page)
        book = load_workbook(io.BytesIO(export_quote(self.quote)), data_only=False)
        values = {row[0].value: row[7].value for row in book['工程报价书'].rows if len(row) >= 8}
        self.assertEqual(values['报价总价（估算）'], 114.45); self.assertEqual(values['措施项目费'], 5.0); self.assertEqual(values['税金'], 9.45)
        sheet = book['编辑后重算']
        self.assertEqual(sheet['B5'].value, '=ROUND((B3-B12)*5.0/100,2)'); self.assertEqual(sheet['B11'].value, '=SUM(B3:B7)+B10')

    def test_default_rate_validation(self):
        self.assertEqual(fee_rates({'quote_measures_rate': '5', 'quote_fees_rate': '0', 'quote_vat_rate': '9'}),
                         {'quote_measures_rate': '5', 'quote_fees_rate': '0', 'quote_vat_rate': '9'})
        for bad in ('150', '-1', 'abc', 'NaN'):
            with self.assertRaises(ValueError):
                fee_rates({'quote_vat_rate': bad})
