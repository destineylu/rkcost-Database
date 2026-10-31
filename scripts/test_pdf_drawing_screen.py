"""Drawing-screen regression tests using real, SHA-indexed PDF evidence."""
from __future__ import annotations
import json,sqlite3,sys,tempfile,unittest
from contextlib import closing
from pathlib import Path
import pymupdf
from run_pdf_corpus_full import ROOT,sources
from pdf_drawing_ocr_screen import classify_page
from pdf_drawing_preocr_apply import METHOD,screen_and_apply

class DrawingSkipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_map=sources()
        cls.ids={sid:next(s for s in source_map.values() if sid in s["aliases"])
                 for sid in ("F0402","F0506","F1133","F0919","F2891","F3014")}

    def actual(self,source_id):
        s=self.ids[source_id]
        with pymupdf.open(ROOT/s["rel"]) as doc:
            return classify_page(Path(s["rel"]).name,doc[0])

    def test_real_drawings_high_confidence(self):
        for sid in ("F0402","F0506","F1133"):
            with self.subTest(source=sid):
                r=self.actual(sid)
                self.assertEqual(r.decision,"SKIP_DRAWING_OCR_CANDIDATE")
                self.assertGreater(r.drawing_vectors,150)

    def test_real_price_examples_never_skipped(self):
        for sid in ("F0919","F2891","F3014"):
            with self.subTest(source=sid):
                self.assertEqual(self.actual(sid).decision,"KEEP_OCR")

    def test_price_table_inside_cad_page_never_skipped(self):
        with pymupdf.open() as doc:
            p=doc.new_page(width=1191,height=842)
            p.insert_text((60,70),"PROJECT MANAGER DESIGNED BY - 1")
            p.insert_text((60,100),"Unit Price RMB 200 Quantity 3 Amount RMB 600")
            for i in range(170):
                p.draw_line((30,150+i*2),(750,150+i*2))
            r=classify_page("01 平面布置图.pdf",p)
            self.assertEqual(r.decision,"KEEP_OCR")
            self.assertEqual(r.reason,"PAGE_CONTAINS_PRICE_OR_BOQ_LANGUAGE")

    def test_title_alone_cannot_skip_scanned_file(self):
        with pymupdf.open() as doc:
            p=doc.new_page(width=1191,height=842)
            r=classify_page("纯图纸平面图.pdf",p)
            self.assertEqual(r.decision,"KEEP_OCR")

    def test_real_db_copy_only_writes_explicit_checkpoints(self):
        from run_pdf_full_bulk_resumable import DB
        with tempfile.TemporaryDirectory() as dirname:
            clone=Path(dirname)/"copy.sqlite3"
            with closing(sqlite3.connect(f"file:{DB.resolve().as_posix()}?mode=ro",
                                        uri=True,timeout=30)) as src:
                with closing(sqlite3.connect(clone)) as dst:
                    src.backup(dst)
            with closing(sqlite3.connect(clone)) as db:
                original=db.execute("select count(*) from machine_page_checkpoint").fetchone()[0]
                drafts=db.execute("select count(*) from machine_row_drafts").fetchone()[0]
            result=screen_and_apply(clone,Path(dirname)/"audit",inspect_limit=35)
            self.assertGreaterEqual(result["newly_skipped_ocr"],0)
            self.assertEqual(result["price_records_created"],0)
            with closing(sqlite3.connect(clone)) as db:
                self.assertEqual(db.execute("select count(*) from machine_row_drafts").fetchone()[0],drafts)
                self.assertEqual(db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],
                                 original+result["newly_skipped_ocr"])
                self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
                for status,method,reason in db.execute(
                    "select status,method,review_reason from machine_page_checkpoint where method=?",(METHOD,)):
                    self.assertEqual(status,"REVIEW_REQUIRED")
                    self.assertTrue(json.loads(reason)["visual_price_absence_not_proven"])
if __name__=="__main__":
    unittest.main(verbosity=2)
