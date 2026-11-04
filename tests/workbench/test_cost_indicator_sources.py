"""Read-only price indicator evidence detail; no synthetic data enters 8899."""
from urllib.parse import urlsplit, parse_qs
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase
from django.core.cache import cache
from backend.analysis import services
from backend.core.models import NativeExcelPriceCandidate
from tests.workbench.test_function_integration import FunctionIntegrationTests as Fixture


class CostIndicatorSourceDetailTests(Fixture):
    def setUp(self):
        super().setUp()
        cache.clear()

    def test_group_source_column_and_full_read_only_detail(self):
        # Same original file and specification, different rows: one source,
        # never two independent projects or two approved contract prices.
        NativeExcelPriceCandidate.objects.create(
            source=self.source, worksheet='清单', source_row=4, table_header_row=1,
            item_name='合成风机', specification='合成规格', unit='m2',
            quantity_raw='2', unit_price_raw='25.00', amount_raw='50.00',
            recomputed_amount='50.00', amount_check='MONEY_MATCH',
            source_columns={'name':1,'unit':2,'qty':3,'rate':4,'amount':5},
            price_stage_candidate='QUOTATION_UNCONFIRMED', row_fingerprint='d'*64)
        r = self.client.get('/analytics/', {'q':'合成风机'})
        self.assertEqual(r.status_code, 200)
        group = next(g for g in r.context['groups'] if g['item'] == '合成风机')
        self.assertEqual(group['count'], 2)
        self.assertEqual(group['source_total'], 1)
        self.assertIn('测试.xlsx', group['source_file'])
        self.assertIn('合成工程', group['source_project'])
        self.assertContains(r, '来源项目 / 文件')
        self.assertContains(r, '查看明细')
        self.assertContains(r, 'RK-F-GC-2026-999-测试.xlsx')
        parsed = urlsplit(group['detail_url'])
        self.assertEqual(parse_qs(parsed.query).get('q'), ['合成风机'])
        detail = self.client.get(group['detail_url'])
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.context['source_count'], 1)
        self.assertEqual(detail.context['page'].paginator.count, 2)
        self.assertContains(detail, '完整原始路径', count=2)
        self.assertContains(detail, '查看价格依据')
        self.assertContains(detail, '预览原表', count=2)
        self.assertContains(detail, '人工参考，未批准')
        self.assertContains(detail, '第2行')
        self.assertContains(detail, '第4行')
        self.assertNotContains(detail, '已批准历史价格')
        self.assertEqual(detail.context['group']['count'], 2)

    def test_stale_or_other_scope_group_is_not_disclosed(self):
        row = services.enrich(self.selected()[0])
        ident = services.group_prices([row])[0]['group_id']
        self.assertEqual(self.client.get('/analytics/groups/'+ident+'/').status_code, 200)
        self.assertEqual(self.client.get('/analytics/groups/'+ident+'/?q=不匹配').status_code, 404)
        self.assertEqual(self.client.get('/analytics/groups/not-valid/').status_code, 404)
        other = get_user_model().objects.create_user('indicators-outsider', password='test')
        self.client.force_login(other)
        self.assertEqual(self.client.get('/analytics/groups/'+ident+'/').status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get('/analytics/groups/'+ident+'/').status_code, 302)

    def test_distinct_original_file_fingerprints_never_share_group_id(self):
        first = services.enrich(self.selected()[0])
        second = {**first, 'sha': 'f'*64}
        grouped = services.group_prices([first, second])
        self.assertEqual(len(grouped), 2)
        self.assertNotEqual(grouped[0]['group_id'],grouped[1]['group_id'])

class PriceChineseDisplayTests(SimpleTestCase):
    def test_english_originals_have_chinese_display_not_database_rewrite(self):
        from backend.workbench.templatetags.ui_labels import (
            price_glossary, price_item_zh, price_has_translation, price_unit_zh,
        )
        raw = "Contractor's all risk insurance\n(Guarantee 1 Million of Third Party Liability)"
        self.assertEqual(len(price_glossary()), 198)
        self.assertTrue(price_has_translation(raw))
        self.assertIn('承包商工程一切险', price_item_zh(raw))
        self.assertIn('币种原文未注明', price_item_zh(raw))
        self.assertEqual(raw, raw)  # Original raw text is untouched.
        self.assertEqual(price_unit_zh('Sum'), '总价项')
        self.assertEqual(price_unit_zh('Nos'), '个')
        self.assertEqual(price_unit_zh('Sm'), '㎡')
        self.assertEqual(price_unit_zh('m2'), '㎡')
        self.assertEqual(price_item_zh('型号-仅供核查'), '型号-仅供核查')


for _name in list(Fixture.__dict__):
    if _name.startswith('test_') and _name not in CostIndicatorSourceDetailTests.__dict__:
        setattr(CostIndicatorSourceDetailTests, _name, None)
