"""Offline fast-first orientation safety regression against frozen source evidence."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import run_pdf_corpus_fastfirst as fast
from run_pdf_corpus_full import DATA, ROOT, sources

class FastFirstSafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources=sources()
        cls.base=DATA/"machine-all-14265-bulk-20261017"
        with sqlite3.connect(f"file:{(cls.base/'machine-drafts.sqlite3').resolve().as_posix()}?mode=ro",
                             uri=True,timeout=30) as db:
            cls.rotated=db.execute(
                "select source_sha256,page_number,draft_count from machine_page_checkpoint "
                "where method like '%ROTATED%'").fetchall()
            cls.recent=db.execute(
                "select source_sha256,page_number,draft_count from machine_page_checkpoint "
                "where method like 'OCR:FRESH_LOCAL%' order by updated_at desc limit 100"
            ).fetchall()

    def first_payload(self,sha,page):
        src=self.base/"ocr-json"/f"{sha[:20]}-p{page:05d}.json"
        return json.loads(src.read_text(encoding="utf8")) if src.is_file() else None

    def test_all_known_rotated_winners_preserved(self):
        checked=0
        for sha,page,rows in self.rotated:
            payload=self.first_payload(sha,page)
            if payload is None:
                continue
            checked+=1
            with self.subTest(sha=sha[:8],page=page):
                self.assertFalse(fast.orientation_fastfirst_defer(self.sources[sha],payload))
        self.assertGreaterEqual(checked,15)

    def test_no_positive_recent_row_deferred(self):
        recent=0;deferred=0
        for sha,page,rows in self.recent:
            payload=self.first_payload(sha,page)
            if payload is None:continue
            recent+=1
            if fast.orientation_fastfirst_defer(self.sources[sha],payload):
                deferred+=1
                self.assertEqual(rows,0)
        self.assertGreaterEqual(recent,95)
        self.assertGreater(deferred,10)

    def test_price_keyword_and_low_confidence_require_rotation(self):
        src=next(s for s in self.sources.values()
                 if fast.quote_priority(s)[0]>=3 and not fast.FAST_FIRST_TITLE_TERMS.search(Path(s["rel"]).name))
        clean=dict(rec_texts=["施工说明普通字段"]*30,rec_scores=[.99]*30)
        self.assertTrue(fast.orientation_fastfirst_defer(src,clean))
        bad=dict(rec_texts=["Unit Price"]+["施工说明普通字段"]*29,rec_scores=[.99]*30)
        self.assertFalse(fast.orientation_fastfirst_defer(src,bad))
        low=dict(rec_texts=["施工说明普通字段"]*30,rec_scores=[.5]*30)
        self.assertFalse(fast.orientation_fastfirst_defer(src,low))

    def test_real_page_does_not_launch_rotated_ocr_when_deferred(self):
        eligible=next((self.sources[sha],page) for sha,page,rows in self.recent
                      if (self.first_payload(sha,page) is not None and
                          fast.orientation_fastfirst_defer(self.sources[sha],self.first_payload(sha,page))))
        source,page=eligible
        original=fast.run_ocr
        calls=[]
        def checked_ocr(*args,**kwargs):
            calls.append(kwargs.get("rotation",0))
            if kwargs.get("rotation",0):
                raise AssertionError("unexpected rotated OCR")
            return original(*args,**kwargs)
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(fast,"run_ocr",side_effect=checked_ocr):
                output=fast.run_page(source,page,self.base,{},'auto',2.0,
                                     {source["sha"]},ocr_on_unmatched=True,
                                     rotation=0,auto_orient=True)
        self.assertEqual(calls,[0])
        self.assertIn("ROTATION_DEFERRED_FAST_FIRST_UNVERIFIED",output["review_reason"])
        self.assertEqual(output["status"],"REVIEW_REQUIRED")

if __name__=="__main__":
    unittest.main(verbosity=2)
