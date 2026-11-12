"""Full-text passage index: reading, locations, ranking, permissions and the assistant tool. No model calls."""
import hashlib
import shutil
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from backend.assistant import passages, tools

DOCX_XML = ('<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body>{}</w:body></w:document>')


def write_docx(path, paragraphs):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('word/document.xml', DOCX_XML.format(''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)))


def row_for(path):
    return {'display_path': str(path), 'path': str(path), 'suffix': path.suffix.lower(),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


class PassageIndexTests(SimpleTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.index = self.root / 'index.sqlite3'
        project = self.root / '望京项目' / '合同'
        project.mkdir(parents=True)
        self.contract = project / '装修施工合同.docx'
        filler = ['第一条 工程概况。' + '本工程为办公楼室内装修。' * 30] * 3
        write_docx(self.contract, filler + ['第八条 质保金为结算价的3%，保修期满两年后无息返还。', '第九条 付款方式：按月进度款支付已完工程量的70%。'])
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = '清单'
        sheet.append(['序号', '项目名称', '单位', '综合单价'])
        sheet.append([1, '轻钢龙骨石膏板吊顶', '㎡', 135])
        self.sheet = self.root / '其他项目' / '报价.xlsx'
        self.sheet.parent.mkdir()
        book.save(self.sheet)
        self.rows = [row_for(self.contract), row_for(self.sheet)]
        self.allowed = {r['sha256']: r['display_path'] for r in self.rows}
        passages.build(self.rows, path=self.index)

    def test_a_clause_is_found_with_a_location_read_file_continues_from(self):
        hits, info = passages.search('质保金', self.allowed, path=self.index)
        self.assertEqual(len(hits), 1)
        self.assertIn('质保金为结算价的3%', hits[0]['text'])
        self.assertGreater(hits[0]['start'], 1)
        # The start offset is read_file's: reading from it shows the passage text.
        text = tools.docx_text(self.contract)[hits[0]['start'] - 1:]
        self.assertTrue(text.startswith(hits[0]['text'][:20]))

    def test_terms_must_all_match_and_the_folder_counts_as_text(self):
        self.assertEqual(passages.search('质保金 吊顶', self.allowed, path=self.index)[0], [])
        hits, _ = passages.search('望京 质保金', self.allowed, path=self.index)
        self.assertEqual([h['path'] for h in hits], [str(self.contract)])
        self.assertEqual(passages.search('其他项目 质保金', self.allowed, path=self.index)[0], [])

    def test_excel_rows_keep_sheet_and_row(self):
        hits, _ = passages.search('石膏板吊顶', self.allowed, path=self.index)
        self.assertEqual((hits[0]['sheet'], hits[0]['start']), ('清单', 1))
        self.assertIn('135', hits[0]['text'])

    def test_files_the_user_cannot_see_are_never_returned(self):
        only_sheet = {self.rows[1]['sha256']: str(self.sheet)}
        self.assertEqual(passages.search('质保金', only_sheet, path=self.index)[0], [])

    def test_unchanged_files_are_not_read_again_and_a_changed_file_is(self):
        self.assertEqual(passages.build(self.rows, path=self.index)['already_indexed'], 2)
        write_docx(self.contract, ['第八条 质保金为结算价的5%。'])
        rows = [row_for(self.contract), self.rows[1]]
        counts = passages.build(rows, path=self.index)
        self.assertEqual(counts.get('ok'), 1)
        hits, _ = passages.search('质保金', {r['sha256']: r['display_path'] for r in rows}, path=self.index)
        self.assertIn('5%', hits[0]['text'])

    def test_replaced_original_with_stale_recorded_hash_is_never_indexed(self):
        from contextlib import closing
        from backend.assistant.passages import connect
        # The ledger can be stale; its recorded hash must never authenticate new bytes.
        recorded_sha = self.rows[0]['sha256']
        write_docx(self.contract, ['保密替换内容，绝不能冒充已登记的合同原文。'])
        counts = passages.build(self.rows, path=self.index)
        self.assertEqual(counts.get('hash_mismatch'), 1)
        with closing(connect(self.index)) as db:
            status, count = db.execute('SELECT status, passages FROM files WHERE sha=?', (recorded_sha,)).fetchone()
        self.assertEqual((status, count), ('hash_mismatch', 0))
        self.assertEqual(passages.search('保密替换内容', {recorded_sha: str(self.contract)}, path=self.index)[0], [])
        self.assertEqual(passages.search('质保金', {recorded_sha: str(self.contract)}, path=self.index)[0], [])

    def test_a_new_copy_in_another_folder_is_found_by_its_folder_without_reading_again(self):
        copy = self.root / '亚运村项目' / '装修施工合同.docx'
        copy.parent.mkdir()
        copy.write_bytes(self.contract.read_bytes())
        rows = self.rows + [dict(self.rows[0], display_path=str(copy), path=str(copy))]
        with mock.patch.object(passages, 'units', side_effect=AssertionError('the file must not be read again')):
            counts = passages.build(rows, path=self.index)
        self.assertEqual(counts.get('renamed'), 1)
        sha = self.rows[0]['sha256']
        # Each user is shown the copy they may see, found by that copy's own folder.
        self.assertEqual(len(passages.search('亚运村 质保金', {sha: str(copy)}, path=self.index)[0]), 1)
        self.assertEqual(passages.search('亚运村 质保金', {sha: str(self.contract)}, path=self.index)[0], [])
        self.assertEqual(len(passages.search('望京 质保金', {sha: str(self.contract)}, path=self.index)[0]), 1)

    def test_an_index_of_an_older_layout_is_read_again(self):
        import sqlite3
        with sqlite3.connect(self.index) as db:
            db.execute("UPDATE meta SET value='passages-v1' WHERE key='schema'")
        counts = passages.build(self.rows, path=self.index)
        self.assertEqual((counts.get('ok'), counts['already_indexed']), (2, 0))

    def test_synonyms_widen_a_term(self):
        write_docx(self.contract, ['墙面修补按实际面积计算。'])
        rows = [row_for(self.contract)]
        passages.build(rows, path=self.index)
        hits, _ = passages.search('墙面修复', {rows[0]['sha256']: str(self.contract)}, path=self.index)
        self.assertEqual(len(hits), 0)  # one term "墙面修复" is a phrase, not split
        hits, _ = passages.search('墙面 修复', {rows[0]['sha256']: str(self.contract)}, path=self.index)
        self.assertEqual(len(hits), 1)

    def test_one_template_clause_is_one_hit_listing_the_other_files(self):
        copies = []
        for name in ('A座', 'B座', 'C座'):
            folder = self.root / name
            folder.mkdir()
            copy = folder / '合同条件.docx'
            write_docx(copy, [f'{name}项目。', '承包人应提交履约保函，金额为合同总价的10%。'])
            copies.append(row_for(copy))
        passages.build(copies, path=self.index)
        allowed = {r['sha256']: r['display_path'] for r in copies}
        hits, info = passages.search('履约保函', allowed, path=self.index)
        self.assertEqual(info['matched_passages'], 3)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]['same_text_count'], 2)
        self.assertEqual(len(hits[0]['same_text_paths']), 2)

    def test_authorized_result_not_lost_behind_three_thousand_other_projects(self):
        from contextlib import closing
        from backend.assistant.passages import connect, grams
        with closing(connect(self.index)) as db:
            # Rank 3,001 foreign, very short passages above a long authorized clause.
            for i in range(3001):
                sha = f'foreign-{i:05d}'
                pid = db.execute(
                    'INSERT INTO passages (sha, loc, sheet, start, text) VALUES (?,?,?,?,?)',
                    (sha, '正文', '', 1, '质保金')).lastrowid
                db.execute('INSERT INTO passage_terms(rowid,body,head) VALUES (?,?,?)',
                           (pid, grams('质保金'), ''))
                db.execute('INSERT INTO files(sha,path,suffix,status,heads) VALUES (?,?,?,?,?)',
                           (sha, f'/private/{sha}.docx', '.docx', 'ok', ''))
            db.commit()
        results, _ = passages.search('质保金', {self.rows[0]['sha256']: str(self.contract)}, path=self.index)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['path'], str(self.contract))

    def test_binary_noise_in_old_word_files_is_dropped(self):
        self.assertTrue(tools.readable_run('承包人应在保修期内承担保修责任'))
        self.assertFalse(tools.readable_run('戼区畯捲獥匠汥捥整卤祴敬'))
        self.assertTrue(tools.readable_run('A3 1200mm'))
        doc = self.root / '旧合同.doc'
        doc.write_bytes(('质保金为结算价的百分之三。' + '\x00' * 4).encode('utf-16le') + '戼区畯捲獥匠汥捥整卤祴敬'.encode('utf-16le'))
        text = tools.doc_text(doc)
        self.assertIn('质保金为结算价的百分之三', text)
        self.assertNotIn('畯捲', text)

    def test_a_hit_found_only_by_folder_name_says_so(self):
        hits, _ = passages.search('望京', self.allowed, path=self.index)
        self.assertTrue(hits and all(h['name_only'] for h in hits))
        hits, _ = passages.search('质保金', self.allowed, path=self.index)
        self.assertFalse(hits[0]['name_only'])

    def test_the_assistant_tool_returns_passages_and_read_arguments(self):
        ctx = {'actor': None, 'files': self.rows, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'can_sql': False}
        with mock.patch.object(passages, 'index_path', return_value=self.index):
            result = tools.run('search_documents', ctx, {'q': '付款方式'})
            self.assertEqual(result['passages'][0]['path'], str(self.contract))
            self.assertEqual(result['passages'][0]['read_file_args']['path'], str(self.contract))
            self.assertEqual(result['passages'][0]['read_file_args']['start'] > 1, True)
            # The read arguments really continue the passage.
            continued = tools.run('read_file', {**ctx, 'files': self.rows}, result['passages'][0]['read_file_args'])
            self.assertTrue(continued['text'].startswith(result['passages'][0]['text'][:15]))

    def test_read_file_accepts_a_path_with_doubled_backslashes(self):
        # Seen with the real model: "D:\\\\程序\\\\…" was refused as "not in your ledger".
        reader = mock.Mock(is_superuser=False, has_perm=lambda perm: False)
        ctx = {'actor': reader, 'files': self.rows, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'can_sql': False}
        doubled = str(self.contract).replace('\\', '\\\\\\\\')
        self.assertIn('质保金', tools.run('read_file', ctx, {'path': doubled})['text'])
        with self.assertRaises(tools.ToolError):
            tools.run('read_file', ctx, {'path': doubled.replace('装修施工合同', '别的合同')})
            # Nothing matches every word: passages matching some words come back, and say so.
            loose = tools.run('search_documents', ctx, {'q': '付款方式 不存在的词语'})
            self.assertIn('部分词', loose['match'])
