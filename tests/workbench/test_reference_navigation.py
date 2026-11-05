"""Narrow history/structured-request screens remain available for audits,
but the daily smart-pricing navigation has one clear entry point.
"""
from types import SimpleNamespace

from django.test import RequestFactory, SimpleTestCase
from django.urls import NoReverseMatch, resolve, reverse

from backend.workbench.navigation import TABS, build


class ReferenceNavigationTests(SimpleTestCase):
    def test_price_lookup_and_analysis_share_one_module(self):
        self.assertEqual([tab[0] for tab in TABS['reference']], ['AI 助手', '分析报告', '价格搜索', '造价指标'])
        request = RequestFactory().get('/analysis/reference/')
        request.user = SimpleNamespace(
            is_authenticated=True, is_superuser=True, has_perm=lambda permission: True,
        )
        result = build(request)
        self.assertEqual(result['nav_module']['key'], 'reference')
        self.assertEqual([t['label'] for t in result['nav_tabs'] if t['active']], ['分析报告'])
        self.assertEqual(resolve(reverse('workbench:historical_cases')).url_name,
                         'historical_cases')
        # The early requirement-structuring pages were retired with the legacy tool index.
        with self.assertRaises(NoReverseMatch):
            reverse('workbench:t12_new')
