"""Isolation/fail-closed V9 regression for three confirmed misses and 41 images."""
from __future__ import annotations
import copy
import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from decimal import Decimal
from run_pdf_corpus_full import DATA,ROOT,sources,sha256
from v9_three_missing_sources import furniture_f0919,scanned_f2891,repair_f3014
from v9_bilingual_price_grid import number

BASE=DATA/"machine-all-14265-bulk-20261017"
OUT=DATA/"v9-isolated-audit-20261018"
DB=BASE/"machine-drafts.sqlite3"

class ThreeSourceAnd41Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",
                                     uri=True,timeout=30)) as c:
            cls.src={s:Path(c.execute("select ocr_json from machine_page_checkpoint "
                         "where source_id=? and page_number=1",(s,)).fetchone()[0])
                     for s in ("F0919","F2891","F3014")}
        cls.data={k:json.loads(p.read_text("utf8")) for k,p in cls.src.items()}

    def test_furniture_six_columns_and_sum(self):
        rows,reason=furniture_f0919(self.data["F0919"])
        self.assertEqual(len(rows),6)
        self.assertEqual([x["printed_ordinal"] for x in rows],
                         ["1.1","1.2","1.3","1.4","1.5","1.6"])
        self.assertEqual(sum(number(x["amount"]) for x in rows),Decimal("58149"))
        self.assertTrue(all(not x["item_name_visual_review_required"] for x in rows))

    def test_f2891_fourteen_subtotal_and_review_unit(self):
        rows,reason=scanned_f2891(self.data["F2891"])
        self.assertEqual(len(rows),14)
        self.assertEqual(reason["printed_subtotal"],"23467.60")
        self.assertEqual(sum(number(x["amount"]) for x in rows),Decimal("23467.6"))
        self.assertTrue(all(x["unit_visual_review_required"] and
                            x["item_name_visual_review_required"] for x in rows))

    def test_f3014_two_items_excluding_tax(self):
        rows,r=repair_f3014(self.data["F3014"])
        self.assertEqual(len(rows),2)
        self.assertEqual(r["tax"],"780.00")
        self.assertEqual(r["document_total"],"6780.00")
        self.assertTrue(all(x["unit_visual_review_required"] for x in rows))
        self.assertEqual({x["printed_ordinal"] for x in rows},{"1","2"})

    def test_tampering_f0919_amount_fail_closed(self):
        src=copy.deepcopy(self.data["F0919"])
        i=src["rec_texts"].index("23,436.00")
        src["rec_texts"][i]="99,436.00"
        result,audit=furniture_f0919(src)
        self.assertEqual(result,[])
        self.assertEqual(audit["reason"],"F0919_ARITHMETIC_NOT_PRINTED_MATCH")

    def test_tampering_f2891_price_fail_closed(self):
        src=copy.deepcopy(self.data["F2891"])
        i=src["rec_texts"].index("1545")
        src["rec_texts"][i]="1546"
        result,audit=scanned_f2891(src)
        self.assertEqual(result,[])
        self.assertEqual(audit["reason"],"F2891_PRINTED_ARITHMETIC_MISMATCH")

    def test_tampering_f3014_tax_fail_closed(self):
        src=copy.deepcopy(self.data["F3014"])
        i=src["rec_texts"].index("780.00")
        src["rec_texts"][i]="7800.00"
        result,audit=repair_f3014(src)
        self.assertEqual(result,[])
        self.assertEqual(audit["reason"],"F3014_TAX_AND_TOTAL_NOT_VERIFIED")

    def test_source_41_row_images_sha_integrity(self):
        path=sorted(OUT.glob("v9-41-ai-image-inspection-*.json"))[-1]
        lines=json.loads(path.read_text("utf8"))
        self.assertEqual(len(lines),41)
        self.assertEqual(len({x["draft_id"] for x in lines}),41)
        for row in lines:
            self.assertFalse(row["formal_price_approved"])
            crop=Path(row["source_crop"]["original_source_crop"])
            self.assertTrue(crop.is_file())
            self.assertEqual(sha256(crop),row["source_row_crop_sha256"])
        resolved=sum(x["visual_issue_category"] in (
            "SOURCE_OCR_COLUMN_FACTOR_AND_ARITHMETIC_MATCH",
            "PRINTED_FREQUENCY_MULTIPLIER_VISUAL_MATCH") for x in lines)
        self.assertEqual(resolved,24)

    def test_live_machine_source_hashes_and_unapproved(self):
        allsources=sources()
        with closing(sqlite3.connect("file:"+DB.resolve().as_posix()+"?mode=ro",
                                     uri=True,timeout=30)) as conn:
            self.assertEqual(conn.execute("pragma quick_check").fetchone()[0],"ok")
            self.assertEqual(conn.execute("select count(*) from machine_row_drafts "
                             "where draft_status!='MACHINE_DRAFT'").fetchone()[0],0)
            for sid in ("F0919","F2891","F3014"):
                row=conn.execute("select source_sha256,draft_count from "
                       "machine_page_checkpoint where source_id=? and page_number=1",
                       (sid,)).fetchone()
                self.assertEqual(row[1],0)
                self.assertEqual(sha256(ROOT/allsources[row[0]]["rel"]),row[0])
if __name__=="__main__":
    unittest.main(verbosity=2)
