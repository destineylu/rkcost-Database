"""Regression proof for source-image corrections and the frozen blind cohort.

The cohort may be not started, partially run, or completed. All invariants
must remain true without assuming a specific processing stage.
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_pdf_corpus_full import DATA,sources,store_page,verified_page_selection
from freeze_pdf_blind_100 import verify,MANIFEST,DEST
from review_pdf_three_exceptions import FIXES,run,DB,QA,digest

class NextStage(unittest.TestCase):
    def test_exact_three_corrected_with_original_ocr_retained(self):
        con=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
        con.row_factory=sqlite3.Row
        try:
            for fix in FIXES:
                r=con.execute("""select r.*,p.ocr_json,p.method from machine_row_drafts r
                                  join machine_page_checkpoint p on r.page_key=p.page_key
                                  where r.source_id=? and r.page_number=? and r.row_index=?""",
                              (fix["source_id"],fix["page"],fix["row_index"])).fetchone()
                self.assertIsNotNone(r)
                self.assertEqual(r["draft_status"],"MACHINE_DRAFT")
                self.assertEqual(r["review_status"],"REVIEW_REQUIRED")
                self.assertEqual(r["arithmetic_status"],"PASS")
                ev=json.loads(r["evidence_json"])
                saved=ev["qa_visual_source_correction"]
                self.assertEqual(saved["source_pdf_sha256"],r["source_sha256"])
                self.assertEqual(saved["approval_status"],"NOT_HUMAN_APPROVED")
                self.assertEqual(saved["original_fields"],fix["before"])
                self.assertEqual(saved["proposed_fields"],fix["after"])
                for f,value in fix["after"].items():self.assertEqual(r[f],value)
                self.assertEqual(saved["original_ocr_json_sha256"],digest(Path(r["ocr_json"])))
                for crop in saved["evidence_crops"]:
                    self.assertEqual(crop["sha256"],digest(Path(crop["path"])))
                raw=json.loads(Path(r["ocr_json"]).read_text(encoding="utf8"))
                self.assertTrue(raw["rec_texts"])
        finally:con.close()

    def test_idempotent_overlay_and_reprocess_protection(self):
        result=run(apply=False)
        self.assertEqual({r["state"] for r in result},{"ALREADY_APPLIED"})
        conn=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
        try:
            for fix in FIXES:
                r=conn.execute("select source_sha256 from machine_page_checkpoint where source_id=?",
                     (fix["source_id"],)).fetchone()
                with self.assertRaisesRegex(RuntimeError,"QA_SOURCE_IMAGE_CORRECTION_PROTECTED"):
                    store_page(conn,dict(sha=r[0]),1,dict(status="REVIEW_REQUIRED",rows=[]),1)
        finally:conn.close()

    def test_frozen_selection_invariant_and_unseen_sources(self):
        v=verify()
        self.assertEqual(v["frozen_page_count"],100)
        self.assertEqual(v["distinct_sources"],73)
        keys=verified_page_selection(MANIFEST,sources())
        self.assertEqual(len(keys),100)
        plan=json.loads(MANIFEST.read_text(encoding="utf8"))
        baseline_pages=plan["previously_processed_page_checkpoints"]
        c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
        earlier={r[0] for r in c.execute(
            "select page_key from machine_page_checkpoint where rowid<=?",(baseline_pages,))}
        now={r[0] for r in c.execute("select page_key from machine_page_checkpoint")}
        c.close()
        self.assertTrue(keys.isdisjoint(earlier))  # genuinely new at freeze time
        self.assertEqual(v["pending_pages"],len(keys-now))
        self.assertEqual(v["already_processed_in_frozen_plan"],len(keys & now))

    def test_corrupted_blind_manifest_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            target=Path(td)/"blind-100-selection.json"
            target.write_bytes(MANIFEST.read_bytes()+b" ")
            (target.parent/"selection.sha256").write_text(
                (DEST/"selection.sha256").read_text(encoding="utf8"),encoding="utf8")
            with self.assertRaisesRegex(ValueError,"FROZEN_SELECTION_SHA256_MISMATCH"):
                verified_page_selection(target,sources())

if __name__=="__main__":
    unittest.main(verbosity=2)
