"""Independent QA observer regression tests. Never touch live machine database."""
from __future__ import annotations
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import surveil_pdf_full_bulk_quality as qa

class QualitySurveillanceTests(unittest.TestCase):
    def test_numeric_checks_and_tolerance(self):
        self.assertEqual(qa.decimal_or_none("1,234.50"),qa.Decimal("1234.50"))
        self.assertIsNone(qa.decimal_or_none("by client"))
        self.assertEqual(qa.arith_check(dict(quantity="48",unit_price="18",amount="864"))["check"],
                         "MATCH_WITH_TOLERANCE")
        self.assertEqual(qa.arith_check(dict(quantity="48",unit_price="18",amount="999"))["check"],
                         "MISMATCH_RECALCULATED")
        self.assertEqual(qa.arith_check(dict(quantity="1",unit_price="--",amount="100"))["check"],
                         "NOT_COMPARABLE")

    def test_isolated_two_runs_advance_audit_cursor(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); db=root/"fixture.sqlite3"; out=root/"quality"
            ocr=root/"ocr.json"
            ocr.write_text(json.dumps({"rec_texts":[
                "Quotation","Unit Price","Amount RMB",
                "Qty","48","Sm","18.00","864.00"]}),encoding="utf8")
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.executescript("""
                  create table source_documents(sha text primary key,source_path text);
                  create table machine_page_checkpoint(
                    page_key text primary key, source_sha256 text,source_id text,
                    page_number integer,status text,method text,draft_count integer,
                    ocr_json text,review_reason text,error text,updated_at text);
                  create table machine_row_drafts(
                    draft_id text primary key,page_key text,source_id text,
                    page_number integer,item_name text,project_feature text,
                    unit text,quantity text,unit_price text,amount text,
                    arithmetic_status text,review_status text,draft_status text);
                """)
                conn.execute("insert into source_documents values (?,?)",
                             ("a"*64,"2026年项目 - 工程报价清单.pdf"))
                conn.execute("insert into machine_page_checkpoint values (?,?,?,?,?,?,?,?,?,?,?)",
                             ("a"*64+":1","a"*64,"F-TST",1,"REVIEW_REQUIRED","OCR",0,
                              str(ocr),"HEADER_NOT_IDENTIFIED",None,"2026-10-17 12:00:00"))
                conn.execute("insert into machine_row_drafts values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             ("d1","a"*64+":1","F-TST",1,"拆除工作","", "Sm",
                              "48","18.00","864.00","PASS","PENDING_VISUAL","MACHINE_DRAFT"))
            with patch.object(qa,"DB",db),patch.object(qa,"OUT",out):
                qa.run()
                first=json.loads((out/"latest-summary.json").read_text(encoding="utf8"))
                self.assertEqual(first["newly_sampled_page_count"],1)
                self.assertEqual(first["price_header_numeric_zero_draft_candidates"],1)
                self.assertEqual(first["model_arithmetic_problem_rows"],0)
                qa.run()
                second=json.loads((out/"latest-summary.json").read_text(encoding="utf8"))
                self.assertEqual(second["newly_sampled_page_count"],0)
                self.assertEqual(second["previously_sampled_page_count"],1)
            with closing(sqlite3.connect(db)) as conn:
                self.assertEqual(conn.execute("select count(*) from machine_row_drafts").fetchone()[0],1)
                self.assertEqual(conn.execute("select status from machine_page_checkpoint").fetchone()[0],
                                 "REVIEW_REQUIRED")
                self.assertEqual(conn.execute("pragma integrity_check").fetchone()[0],"ok")

if __name__=="__main__":
    unittest.main(verbosity=2)
