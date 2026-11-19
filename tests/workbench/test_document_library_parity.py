"""Functional parity regressions; all records live in the isolated test database."""
import hashlib
import tempfile
from pathlib import Path
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from backend.core.models import CaseCluster, SourceAsset, SourceOccurrence
from backend.core.document_models import DocumentAccessRule


@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True, NAS_DEPLOYMENT=True, WORKBENCH_MODE='registry')
class LibraryParityTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.override = override_settings(SOURCE_HOME=self.root, WORKBENCH_ROOT=self.root/'runtime')
        self.override.enable()
        self.addCleanup(self.override.disable)
        self.admin = get_user_model().objects.create_superuser('parity-admin', password='test-only')
        self.reader = get_user_model().objects.create_user('parity-reader')
        self.restricted = get_user_model().objects.create_user('parity-restricted')
        self.project = CaseCluster.objects.create(key='parity-A', name='A座装修改造', kind='project')
        self.secret_project = CaseCluster.objects.create(key='parity-secret', name='秘密工程', kind='project')
        self.a = self.make('A座装修改造/卫生间/清单.xlsx', self.project)
        self.b = self.make('A座装修改造/卫生间/合同.pdf', self.project)
        self.secret = self.make('秘密工程/隐藏目录/秘密.pdf', self.secret_project)
        for user, actions in ((self.reader, ['search','preview','copy']), (self.restricted, ['search','preview'])):
            DocumentAccessRule.objects.create(user=user, cluster=self.project, actions=actions, effect='allow', reason='隔离测试', created_by=self.admin)
        self.client.force_login(self.reader)

    def make(self, relative, project):
        asset = SourceAsset.objects.create(sha256=hashlib.sha256(relative.encode()).hexdigest(), size_bytes=1, extension=Path(relative).suffix)
        return SourceOccurrence.objects.create(asset=asset, cluster=project, original_path=str(self.root/relative), registry_namespace='parity', registry_id=relative)

    def get(self, **params):
        return self.client.get('/file-library/', params)

    def test_folder_first_and_parent_navigation(self):
        response = self.get(q='卫生间')
        self.assertEqual(response.status_code, 200)
        folders = response.context['folders']
        self.assertEqual(len(folders), 1)
        self.assertEqual(folders[0]['count'], 2)
        body = response.content.decode()
        self.assertLess(body.index('文件夹命中'), body.index('文件结果'))
        response = self.get(folder=folders[0]['key'])
        self.assertEqual({o.pk for o in response.context['page']}, {self.a.pk, self.b.pk})
        self.assertTrue(response.context['parent_url'])
        self.assertContains(response, '返回上级')

    def test_unauthorized_folder_ids_names_and_counts_are_hidden(self):
        self.client.force_login(self.admin)
        folder = self.get(q='隐藏目录').context['folders'][0]['key']
        self.client.force_login(self.reader)
        self.assertEqual(self.get(folder=folder).status_code, 404)
        self.assertEqual(self.get(folder='../../秘密工程').status_code, 404)
        response = self.get()
        self.assertNotContains(response, '秘密')
        self.assertEqual(response.context['page'].paginator.count, 2)

    def test_project_multiword_and_file_kind_filters(self):
        response = self.get(q='A座装修改造 清单', kind='excel')
        self.assertEqual([o.pk for o in response.context['page']], [self.a.pk])
        response = self.get(kind='pdf')
        self.assertEqual([o.pk for o in response.context['page']], [self.b.pk])
        self.assertEqual(self.get(project=str(self.secret_project.pk)).context['page'].paginator.count, 0)
        self.assertNotContains(self.get(), '秘密工程')

    def test_real_status_filter_and_no_false_business_approval(self):
        rows = [{'path': self.a.original_path, 'sha256': self.a.asset.sha256, 'native_complete_rows': 4,
                 'technical_status': 'EXTRACTED_PENDING_BUSINESS_REVIEW'}]
        with patch('backend.workbench.document_library.ledger_rows', return_value=rows):
            response = self.get(state='priced')
        self.assertEqual([o.pk for o in response.context['page']], [self.a.pk])
        self.assertContains(response, '待合同及业务确认')
        self.assertContains(response, '不代表业务批准')

    def test_content_search_uses_same_type_project_and_folder_scope(self):
        with patch('backend.workbench.document_views.content_hits', return_value={'hits': [], 'matched': 0}) as search:
            self.get(q='质保金', kind='pdf')
        supplied = search.call_args.kwargs['occurrences']
        self.assertEqual([o.pk for o in supplied], [self.b.pk])

    def test_revoke_takes_effect_for_existing_directory_link(self):
        key = self.get(q='卫生间').context['folders'][0]['key']
        DocumentAccessRule.objects.filter(user=self.reader).update(revoked_at=timezone.now())
        self.assertEqual(self.get(folder=key).status_code, 404)

    def test_restricted_account_sees_navigation_without_copy_or_download(self):
        self.client.force_login(self.restricted)
        response = self.get(q='卫生间')
        self.assertEqual(response.context['folders'][0]['count'], 2)
        self.assertNotContains(response, '原件下载</a>')
        self.assertNotContains(response, '/open/')

    def test_nas_admin_original_search_enters_secure_browser(self):
        self.client.force_login(self.admin)
        response = self.client.get('/contract-search/', {'q':'卫生间'})
        self.assertTemplateUsed(response, 'workbench/documents/library.html')
        self.assertNotContains(response, '打开文件夹')

    def test_duplicate_hash_does_not_reveal_hidden_paths(self):
        duplicate = SourceOccurrence.objects.create(asset=self.a.asset, cluster=self.secret_project,
            original_path=str(self.root/'秘密工程/影子/清单.xlsx'), registry_namespace='parity', registry_id='duplicate')
        response = self.get(q='清单')
        self.assertEqual([o.pk for o in response.context['page']], [self.a.pk])
        self.assertNotContains(response, '影子')

    def test_document_library_compact_search_keeps_all_filters(self):
        response = self.get(q='卫生间', kind='pdf', project=str(self.project.pk))
        self.assertContains(response, 'class="panel document-library-search"')
        for control in ('library-q', 'library-kind', 'library-state', 'library-project'):
            self.assertContains(response, 'id="' + control + '"')
        self.assertContains(response, 'name="q" value="卫生间"')
        self.assertContains(response, 'value="pdf" selected')
        self.assertContains(response, 'type="submit">检索</button>')
        self.assertContains(response, '登记及提取状态不代表业务批准')

    def test_filter_urls_preserve_values_and_escape_query(self):
        response = self.get(q='卫生间', kind='pdf', state='', project=str(self.project.pk))
        self.assertIn('kind=pdf', response.context['folders'][0]['url'])
        self.assertIn('project=', response.context['folders'][0]['url'])
        self.assertNotContains(self.get(q='<script>alert(1)</script>'), '<script>alert(1)</script>')

    def test_framework_root_uses_nas_mount_and_retains_explicit_override(self):
        from backend.workbench.framework_agreements import root
        self.assertEqual(root(), self.root/'框架协议')
        with override_settings(FRAMEWORK_AGREEMENT_ROOT=str(self.root/'custom')):
            self.assertEqual(root(), self.root/'custom')

    def test_historical_contract_number_search_requires_every_source(self):
        from backend.suppliers.models import HistoricalContract
        row = HistoricalContract.objects.create(key='parity-history', code='RK-TEST-086', title='历史装修合同',
            folder='A座装修改造', kind='purchase', state='auto', facts={'contract_number':'RK-REAL-NUMBER'},
            sources=[{'path':self.a.original_path, 'sha256':self.a.asset.sha256}], rule_version='test')
        self.assertEqual([o.pk for o in self.get(q='RK-REAL-NUMBER').context['page']], [self.a.pk])
        row.sources.append({'path':self.secret.original_path, 'sha256':self.secret.asset.sha256})
        row.save()
        self.assertEqual(self.get(q='RK-REAL-NUMBER').context['page'].paginator.count, 0)

    def test_export_requires_separate_right_and_contains_only_visible_results(self):
        import io
        from openpyxl import load_workbook
        self.assertEqual(self.get(export='xlsx').status_code, 403)
        rule = DocumentAccessRule.objects.get(user=self.reader)
        rule.actions += ['export']
        rule.save()
        response = self.get(kind='pdf', export='xlsx')
        self.assertEqual(response.status_code, 200)
        rows = list(load_workbook(io.BytesIO(response.content), read_only=True).active.values)
        self.assertEqual(len(rows), 2)
        self.assertIn('合同.pdf', rows[1][0])
        self.assertNotIn('秘密', str(rows))
        self.assertNotIn(str(self.root), str(rows))

    def test_existing_help_is_reachable_from_scoped_navigation(self):
        response = self.get()
        self.assertContains(response, '使用指南</a>')
        self.assertEqual(self.client.get('/help/').status_code, 200)

    def test_library_remains_in_data_module_for_administrator(self):
        from backend.workbench.navigation import active_module
        self.assertEqual(active_module('/file-library/'), 'data')

    def test_hidden_sibling_in_same_directory_never_changes_visible_count(self):
        hidden=self.make('A座装修改造/卫生间/秘密附件.pdf', self.secret_project)
        response=self.get(q='卫生间')
        self.assertEqual(response.context['folders'][0]['count'],2)
        self.assertNotContains(response,'秘密附件')
