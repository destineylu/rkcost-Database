"""Unified navigation, plain-language labels and the read-only agreement ledger."""
import tempfile
from pathlib import Path
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from openpyxl import Workbook
from backend.analysis.local_intent import describe
from backend.workbench import navigation
from backend.workbench.templatetags import ui_labels


class LabelTests(TestCase):
    def test_stage_and_check_codes_become_plain_language(self):
        self.assertEqual(ui_labels.stage_label('CONTRACT_ATTACHMENT_UNCONFIRMED'), '合同附件（待核）')
        self.assertEqual(ui_labels.stage_label('SETTLEMENT'), '结算')
        self.assertEqual(ui_labels.stage_label(''), '阶段未知')
        self.assertEqual(ui_labels.stage_label('NEW_CODE'), 'NEW_CODE')
        self.assertEqual(ui_labels.check_label('MONEY_MATCH'), '金额已复核')
        self.assertEqual(ui_labels.check_level('MONEY_MISMATCH_REVIEW'), 'danger')
        self.assertEqual(ui_labels.check_label('MULTI_CONTEXT_RATE_COL_8'), '多口径单价')
        self.assertEqual(ui_labels.unknown_dash('UNKNOWN'), '—')
        self.assertEqual(ui_labels.filename('D:\\a\\b\\清单.xlsx'), '清单.xlsx')
        self.assertEqual(ui_labels.dirname('D:\\a\\b\\清单.xlsx'), 'D:/a/b')
        self.assertEqual(ui_labels.bar_step(57), 6)
        self.assertEqual(ui_labels.quote_operation('quotation.remove'), '删除子目')

    def test_requirement_description_reads_location_area_and_work(self):
        facts = describe('A座8层约50㎡办公室装修恢复，需要拆除原吊顶、重新安装石膏板吊顶，并完成乳胶漆修复。')
        self.assertEqual(facts['位置'], 'A座8层')
        self.assertEqual(facts['面积'], '50㎡')
        self.assertEqual(facts['工程类型'], '装修恢复')
        self.assertIn('乳胶漆', facts['施工内容'])
        self.assertEqual(describe('询价'), {})


class NavigationTests(TestCase):
    def test_paths_resolve_to_business_modules(self):
        cases = {'/': 'home', '/analysis/': 'reference', '/analysis/quotations/x/': 'quotes',
                 '/analytics/': 'reference', '/framework/agreements/': 'framework',
                 '/business/work-orders/x/': 'framework', '/suppliers/contracts/': 'suppliers',
                 '/prices/unified/': 'reference', '/prices/unified/upload/': 'data', '/review-center/': 'framework',
                 '/business/price-batches/x/': 'framework', '/business/master-data/': 'data',
                 '/contract-search/': 'data', '/data/pending/': 'data',
                 '/system/settings/': 'system'}
        for path, module in cases.items():
            self.assertEqual(navigation.active_module(path), module, path)

    def test_retired_legacy_pages_are_gone(self):
        admin = User.objects.create_superuser('ui-retired', password='fixture-only')
        self.client.force_login(admin)
        for path in ('/system/legacy/', '/requests/', '/v9-review/', '/v9-review/v12-held/', '/v14-quality/', '/v16-quality/', '/demo/', '/demo/review/'):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        page = self.client.get('/system/settings/')
        self.assertNotContains(page, '历史专项工具')
        self.assertNotIn('历史专项工具', [t['label'] for t in page.context['nav_tabs']])
        self.assertNotContains(self.client.get('/help/'), '历史专项工具')

    def test_supplier_dashboard_keeps_its_own_entry(self):
        admin = User.objects.create_superuser('ui-supplier-admin', password='fixture-only')
        self.client.force_login(admin)
        response = self.client.get('/suppliers/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['nav_module']['label'], '供应商看板')
        self.assertEqual([t['label'] for t in response.context['nav_tabs']], ['供应商总览', '供应商档案', '准入管理', '合同与履约', '评价与评级', '风险与审批'])
        self.assertEqual([t['label'] for t in response.context['nav_tabs'] if t['active']], ['供应商总览'])
        self.assertEqual(navigation.active_module('/suppliers/contracts/'), 'suppliers')

    def test_shell_groups_modules_and_marks_active_tab(self):
        admin = User.objects.create_superuser('ui-admin', password='fixture-only')
        self.client.force_login(admin)
        response = self.client.get('/help/')
        html = response.content.decode()
        sidebar = html[html.index('<nav aria-label="主导航">'):html.index('</nav>', html.index('<nav aria-label="主导航">'))]
        for label in ('工作台', '查价与分析', '工程报价', '框架协议结算', '供应商看板', '资料中心', '系统管理'):
            self.assertIn(label, sidebar)
        for retired in ('审核中心', '历史价格库', '造价指标库', '资料检索'):
            self.assertNotIn(retired, sidebar)
        self.assertEqual([t['label'] for t in response.context['nav_tabs'] if t['active']], ['使用指南'])
        # Design system 2.0: one module bar with underlined tabs replaces the colourful card grid.
        self.assertContains(response, 'class="module-bar"')
        self.assertContains(response, 'class="module-tab active" aria-current="page"')
        self.assertNotContains(response, 'menu-card')
        self.assertNotContains(response, 'style="')

    def test_reader_without_price_rights_sees_no_restricted_modules(self):
        reader = User.objects.create_user('ui-reader', password='fixture-only')
        self.client.force_login(reader)
        response = self.client.get('/help/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        sidebar = html[html.index('<nav aria-label="主导航">'):html.index('</nav>', html.index('<nav aria-label="主导航">'))]
        self.assertIn('工程报价', sidebar)
        for hidden in ('查价与分析', '框架协议结算', '供应商看板', '资料中心'):
            self.assertNotIn(hidden, sidebar)
        self.assertNotContains(response, 'name="q" placeholder="搜索历史价格')


class FrameworkStepNavigationTests(TestCase):
    def test_admin_steps_have_real_navigation_targets(self):
        admin = User.objects.create_superuser('ui-framework-steps-admin', password='fixture-only')
        self.client.force_login(admin)
        response = self.client.get('/framework/')
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        steps = html.split('<nav class="stepper"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('href="/framework/agreements/"', steps)
        self.assertIn('href="/business/contracts/new/"', steps)
        self.assertIn('href="/review-center/"', steps)
        self.assertEqual(steps.count('href="/framework/summary/"'), 2)
        self.assertIn('class="step-unavailable"', steps)
        self.assertEqual(steps.count('class="step-link'), 5)

    def test_settlement_reader_is_not_sent_to_price_review(self):
        from django.contrib.auth.models import Permission
        reader = User.objects.create_user('ui-framework-steps-reader', password='fixture-only')
        reader.user_permissions.add(Permission.objects.get(codename='view_business_settlement'))
        self.client.force_login(reader)
        response = self.client.get('/framework/')
        self.assertEqual(response.status_code, 200)
        steps = response.content.decode().split('<nav class="stepper"', 1)[1].split('</nav>', 1)[0]
        self.assertNotIn('href="/review-center/"', steps)
        self.assertIn('需相应权限方可办理', steps)


class AgreementLedgerTests(TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        folder = self.root / '2026-2028标识制作（任意门）'
        folder.mkdir()
        (folder / '标识制作合同.doc').write_bytes(b'synthetic contract')
        book = Workbook(); sheet = book.active; sheet.title = '报价'
        sheet.append(['序号', '名称', '单位', '单价'])
        sheet.append([1, '门牌', '个', 15])
        book.save(folder / '报价明细.xlsx')

    def test_ledger_lists_agreement_files_and_previews_price_sheet(self):
        admin = User.objects.create_superuser('ui-ledger', password='fixture-only')
        self.client.force_login(admin)
        with override_settings(FRAMEWORK_AGREEMENT_ROOT=str(self.root)):
            response = self.client.get('/framework/agreements/')
            self.assertContains(response, '2026-2028标识制作（任意门）')
            self.assertContains(response, '相对方线索：任意门')
            self.assertContains(response, 'Excel 1 份 · 已入库 0')
            from backend.workbench.framework_agreements import key_for
            detail = self.client.get(f'/framework/agreements/{key_for("2026-2028标识制作（任意门）")}/')
            self.assertContains(detail, '门牌')
            self.assertContains(detail, '协议正文')
            self.assertEqual(self.client.get('/framework/agreements/unknown-key/').status_code, 404)
            outside = self.client.get(f'/framework/agreements/{key_for("2026-2028标识制作（任意门）")}/?file=../secret.xlsx')
            self.assertEqual(outside.status_code, 200)
            self.assertNotContains(outside, '价格清单预览')

    def test_ledger_requires_settlement_view_permission(self):
        reader = User.objects.create_user('ui-ledger-reader', password='fixture-only')
        self.client.force_login(reader)
        with override_settings(FRAMEWORK_AGREEMENT_ROOT=str(self.root)):
            self.assertEqual(self.client.get('/framework/agreements/').status_code, 403)
