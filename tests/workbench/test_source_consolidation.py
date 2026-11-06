"""Source consolidation: a stored old-folder path still reaches its file after the copy was taken out."""
import json
import tempfile
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, override_settings

from backend.ingestion import source_paths


class ConsolidationMapTests(SimpleTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / '融科'
        kept = self.home / '融科2025-2026合同成本' / 'A座' / '合同.docx'
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b'same')
        (self.home / '融科' / 'A座').mkdir(parents=True)
        self.map = Path(tmp.name) / 'path_map.json'
        self.map.write_text(json.dumps({'schema': 'source-consolidation-map-v1', 'entries': {'A座/合同.docx': {'new': 'A座/合同.docx', 'sha256': 'x'}},
                                        'folders': {'b座': 'B座'}}, ensure_ascii=False), encoding='utf-8')
        patcher = mock.patch.object(source_paths, 'SOURCE_HOME', self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.kept = kept
        self.old = self.home / '融科' / 'A座' / '合同.docx'

    def test_missing_old_file_resolves_to_the_kept_copy(self):
        stored = r'D:\程序\database\融科\融科\A座\合同.docx'
        with override_settings(SOURCE_CONSOLIDATION_MAP=str(self.map)):
            self.assertEqual(source_paths.local_original(stored), self.kept)
            self.assertEqual(source_paths.local_original('融科/融科/A座/合同.docx'), self.kept)    # relative spelling
            self.assertEqual(source_paths.local_original(stored, consolidated=False), self.old)  # identity stays its own
            self.assertEqual(source_paths.local_original(r'D:\程序\database\融科\融科\B座'), self.home / '融科2025-2026合同成本' / 'B座')

    def test_nothing_changes_while_the_old_file_exists_or_without_a_map(self):
        stored = r'D:\程序\database\融科\融科\A座\合同.docx'
        self.assertEqual(source_paths.local_original(stored), self.old)                          # no map configured
        self.old.write_bytes(b'same')
        with override_settings(SOURCE_CONSOLIDATION_MAP=str(self.map)):
            self.assertEqual(source_paths.local_original(stored), self.old)
        self.assertEqual(source_paths.local_original(r'C:\elsewhere\x.pdf'), Path(r'C:\elsewhere\x.pdf'))
