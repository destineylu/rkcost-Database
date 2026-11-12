"""Full-text passages under document permissions: text needs the copy action, AI needs ai+copy,
grants are checked by path and hash, and a folder name never leaks another project's copy.
Synthetic files and an in-memory database only."""
import hashlib
import tempfile
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from backend.assistant import passages, tools
from backend.core.document_models import DocumentAccessRule
from backend.core.models import AuditEvent, CaseCluster, SourceAsset, SourceOccurrence
from backend.workbench.data_progress import ledger_rows
from tests.workbench.test_passages import write_docx


@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True, WORKBENCH_MODE='registry')
class PassagePermissionTests(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        override = override_settings(WORKBENCH_ROOT=self.root, PASSAGE_INDEX_DIR=self.root / 'passage-index')
        override.enable()
        self.addCleanup(override.disable)
        users = get_user_model().objects
        self.admin = users.create_superuser('passage-admin', password='test-only-password')
        self.reader, self.restricted, self.ai_user, self.outsider = (users.create_user(n) for n in ('reader', 'restricted', 'ai_user', 'outsider'))
        a, b = CaseCluster.objects.create(key='A', name='望京项目', kind='project'), CaseCluster.objects.create(key='B', name='保密项目', kind='project')
        self.folder_a = self.root / 'document-library' / '望京项目'
        folder_b = self.root / 'document-library' / '保密项目'
        # The same contract template sits in both projects (one content hash, two copies).
        self.contract_a = self.place(self.folder_a / '施工合同.docx', a, ['第八条 质保金为结算价的3%，两年后无息返还。'])
        self.contract_b = self.place(folder_b / '施工合同.docx', b, ['第八条 质保金为结算价的3%，两年后无息返还。'])
        self.secret = self.place(folder_b / '补充协议.docx', b, ['违约金按日万分之五计算。'])
        for user, actions in ((self.reader, ['search', 'preview', 'copy']), (self.restricted, ['search', 'preview']),
                              (self.ai_user, ['search', 'preview', 'copy', 'ai'])):
            DocumentAccessRule.objects.create(user=user, folder=str(self.folder_a), actions=actions, effect='allow',
                                              reason='测试授权', created_by=self.admin)
        passages.build(ledger_rows(self.admin))

    def place(self, path, project, paragraphs):
        path.parent.mkdir(parents=True, exist_ok=True)
        write_docx(path, paragraphs)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        asset, _ = SourceAsset.objects.get_or_create(sha256=sha, defaults={'size_bytes': path.stat().st_size, 'extension': '.docx'})
        return SourceOccurrence.objects.create(asset=asset, cluster=project, registry_namespace='passage-test',
                                               registry_id=str(path), original_path=str(path))

    def library(self, user, q):
        self.client.force_login(user)
        response = self.client.get('/file-library/', {'q': q})
        self.assertEqual(response.status_code, 200)
        return response

    def test_the_index_was_built_from_all_three_files(self):
        self.assertEqual(passages.stats()['files'], {'ok': 2})  # two distinct contents

    def test_file_library_shows_text_only_where_text_is_granted(self):
        response = self.library(self.reader, '质保金')
        hits = response.context['content']['hits']
        self.assertEqual([h['occurrence'].pk for h in hits], [self.contract_a.pk])
        self.assertContains(response, '结算价的3%')
        self.assertContains(response, '?page=1')
        self.assertEqual(self.library(self.reader, '违约金').context['content']['hits'], [])
        self.assertTrue(AuditEvent.objects.filter(actor=self.reader, operation='document.text_search').exists())
        # A preview-only account keeps file-name search; no passage text reaches it.
        response = self.library(self.restricted, '质保金')
        self.assertEqual(response.context['content']['hits'], [])
        self.assertNotContains(response, '结算价的3%')
        self.assertEqual(self.library(self.outsider, '质保金').context['content']['hits'], [])

    def test_a_folder_name_never_reveals_another_projects_copy(self):
        # Identical content exists under 保密项目, which the reader has no grant for.
        self.assertEqual(self.library(self.reader, '保密项目 质保金').context['content']['hits'], [])
        self.assertEqual(len(self.library(self.reader, '望京项目 质保金').context['content']['hits']), 1)
        admin_hits = passages.search('保密项目 违约金', passages.permitted_paths(self.admin, ledger_rows(self.admin), ('copy',)))[0]
        self.assertEqual(len(admin_hits), 1)

    def test_copy_only_and_explicit_search_deny_never_reveal_document_text(self):
        DocumentAccessRule.objects.filter(user=self.reader).delete()
        DocumentAccessRule.objects.create(
            user=self.reader, folder=str(self.folder_a),
            actions=['copy'], effect='allow', reason='仅允许复制，禁止检索',
            created_by=self.admin)
        page = self.library(self.reader, '质保金')
        self.assertEqual(page.context['page'].paginator.count, 0)
        self.assertEqual(page.context['content']['hits'], [])
        self.assertNotContains(page, '结算价的3%')
        DocumentAccessRule.objects.create(
            user=self.reader, folder=str(self.folder_a),
            actions=['search'], effect='allow', reason='仅补足检索', created_by=self.admin)
        self.assertEqual(len(self.library(self.reader, '质保金').context['content']['hits']), 1)
        DocumentAccessRule.objects.create(
            user=self.reader, occurrence=self.contract_a,
            actions=['search'], effect='deny', reason='禁止该文件检索',
            created_by=self.admin)
        self.assertEqual(self.library(self.reader, '质保金').context['content']['hits'], [])

    def test_two_permitted_copies_can_be_searched_by_each_own_folder(self):
        DocumentAccessRule.objects.create(
            user=self.reader, occurrence=self.contract_b,
            actions=['search', 'copy'], effect='allow',
            reason='另一个项目中授权的同内容文件', created_by=self.admin)
        a = self.library(self.reader, '望京项目 质保金').context['content']['hits']
        b = self.library(self.reader, '保密项目 质保金').context['content']['hits']
        self.assertEqual([h['occurrence'].pk for h in a], [self.contract_a.pk])
        self.assertEqual([h['occurrence'].pk for h in b], [self.contract_b.pk])
        self.assertEqual(self.library(self.reader, '保密项目 违约金').context['content']['hits'], [])

    def test_the_assistant_tool_needs_ai_and_text_rights(self):
        ctx = {'actor': self.ai_user, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': False}
        result = tools.run('search_documents', ctx, {'q': '质保金'})
        self.assertEqual(len(result['passages']), 1)
        self.assertIn('望京项目', result['passages'][0]['path'])
        self.assertNotIn('same_text_in_other_files', result['passages'][0])  # the 保密项目 copy is not mentioned
        self.assertEqual(tools.run('search_documents', ctx, {'q': '违约金'})['passages'], [])
        # The read arguments open the passage through the permission-checked reader.
        text = tools.run('read_file', ctx, result['passages'][0]['read_file_args'])['text']
        self.assertIn('质保金', text)
        # Text rights without AI rights: nothing goes to the model.
        reader_ctx = dict(ctx, actor=self.reader)
        self.assertEqual(tools.run('search_documents', reader_ctx, {'q': '质保金'})['passages'], [])
        # A deny takes effect on the next call.
        DocumentAccessRule.objects.create(user=self.ai_user, occurrence=self.contract_a, actions=['ai'], effect='deny',
                                          reason='撤销AI', created_by=self.admin)
        fresh_ctx = dict(ctx, document_rights=None)
        self.assertEqual(tools.run('search_documents', fresh_ctx, {'q': '质保金'})['passages'], [])

    def test_revoking_the_grant_empties_the_library_hits(self):
        rule = DocumentAccessRule.objects.get(user=self.reader)
        self.assertEqual(len(self.library(self.reader, '质保金').context['content']['hits']), 1)
        rule.revoked_at = timezone.now()
        rule.save()
        self.assertEqual(self.library(self.reader, '质保金').context['content']['hits'], [])

    def test_an_approved_upload_is_found_by_its_text_and_its_folder(self):
        import io
        import zipfile
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.core.management import call_command
        from backend.workbench.document_uploads import review, stage
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, 'w') as archive:
            archive.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
            archive.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                             '<w:body><w:p><w:r><w:t>补充条款：保修金比例调整为百分之二。</w:t></w:r></w:p></w:body></w:document>')
        item = stage(self.admin, SimpleUploadedFile('补充条款.docx', raw.getvalue()), str(self.folder_a))
        second = get_user_model().objects.create_superuser('passage-reviewer', password='test-only-password')
        review(second, item.pk, True, '来源已核对')
        call_command('build_passage_index', user='passage-admin', stdout=io.StringIO())
        self.assertEqual(len(self.library(self.reader, '保修金比例').context['content']['hits']), 1)
        self.assertEqual(len(self.library(self.reader, '望京项目 保修金比例').context['content']['hits']), 1)
        self.assertEqual(self.library(self.restricted, '保修金比例').context['content']['hits'], [])

    def test_the_index_command_needs_a_system_administrator(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('build_passage_index', user='reader')

    def test_administrators_search_everything_on_the_original_page(self):
        self.client.force_login(self.admin)
        response = self.client.get('/contract-search/', {'q': '违约金'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['content']['hits']), 1)
        self.assertTrue(AuditEvent.objects.filter(actor=self.admin, operation='document.text_search').exists())
