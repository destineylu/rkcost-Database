"""Real OCR regression tests for the 17-page exception cohort.

Tests source-page text coordinates; never asserts visual/manual approval.
"""
import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from run_pdf_corpus_full import DATA

DB = DATA / "full-corpus-machine-01" / "machine-drafts.sqlite3"
ROT = DATA / "full-corpus-machine-01" / "qa-reports" / "rotated-ocr"


def original_ocr(sid):
    conn = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    try:
        item = conn.execute(
            "select ocr_json from machine_page_checkpoint where source_id=? and page_number=1",
            (sid,)).fetchone()
    finally:
        conn.close()
    assert item is not None, sid
    return json.loads(Path(item[0]).read_text(encoding="utf8"))


class SpecialOCR(unittest.TestCase):
    def test_service_contract_count_discount_not_unit_price(self):
        obj = original_ocr("F3478")
        rows, issues = reconstruct(obj)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["unit"], rows[0]["quantity"], rows[0]["unit_price"], rows[0]["amount"]),
                         ("台", "4", "8000.00", "32000.00"))
        self.assertIn("OCR_UNIT_INFERRED_FROM_EXPLICIT_HEADER_OR_QUANTITY_TOKEN",
                      rows[0]["evidence"]["issues"])
        self.assertTrue(any("30000.00" in t for t in obj["rec_texts"]))
        self.assertNotEqual(rows[0]["amount"], "30000.00")

    def test_monthly_kg_vs_packing(self):
        rows, _ = reconstruct(original_ocr("F3281"))
        self.assertEqual(len(rows), 5)
        self.assertEqual([(x["unit"], x["quantity"], x["unit_price"], x["amount"]) for x in rows],
                         [("kg","1","115","115"),("kg","3","150","450"),
                          ("kg","50","36","1800"),("kg","5","95","475"),
                          ("kg","25","25","625")])
        self.assertEqual(sum(int(x["amount"]) for x in rows), 3465)
        self.assertTrue(all("OCR_MONTHLY_QUANTITY_PER_KG_PRICE_BASIS_REQUIRES_CHECK" in
                            x["evidence"]["issues"] for x in rows))

    def test_compound_header_fire_door_price(self):
        rows, _ = reconstruct(original_ocr("F3284"))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["item_name"], rows[0]["unit"], rows[0]["quantity"], rows[0]["unit_price"]),
                         ("单档防火门更换", "樘", "31", "8776.68"))
        self.assertIsNone(rows[0]["amount"])

    def test_split_quantity_charger(self):
        rows, rejects = reconstruct(original_ocr("F3370"))
        self.assertEqual(len(rows), 6)
        self.assertEqual((rows[0]["unit"], rows[0]["quantity"], rows[0]["unit_price"], rows[0]["amount"]),
                         ("台", "1", "24000.00", "24000.00"))
        self.assertTrue(any(x["item_name"] == "配电箱采购 及安装" and x["amount"] == "4000.00" for x in rows))
        self.assertTrue(rejects)

    def test_thermal_invalid_price_stays_invalid(self):
        rows, _ = reconstruct(original_ocr("F1473"))
        self.assertEqual(len(rows), 4)
        self.assertEqual((rows[0]["quantity"], rows[0]["unit"], rows[0]["unit_price"], rows[0]["amount"]),
                         ("45.00", "m", "380", "17100"))
        self.assertTrue(any(x["arithmetic_status"] == "INVALID_NUMBER" for x in rows))

    def test_replay_rotation_is_preserved(self):
        from run_pdf_corpus_full import effective_rotation
        self.assertEqual(effective_rotation(0,"OCR:ROTATED_CW90_OCR_CACHE",True),90)
        self.assertEqual(effective_rotation(0,"OCR:FRESH_ROTATED_CW270_PPOCR_V5_SERVER",True),270)
        self.assertEqual(effective_rotation(0,"OCR:CURRENT_OCR_CACHE",True),0)
        self.assertEqual(effective_rotation(180,"OCR:ROTATED_CW90_OCR_CACHE",True),180)
        self.assertEqual(effective_rotation(0,"OCR:ROTATED_CW90_OCR_CACHE",False),0)

    def test_rotated_price_scan_and_aggregate_not_turned_to_unit_price(self):
        for sid, expected_count, expected_first in [
            ("F3341", 1, ("30","1480","44400")),
            ("F3163", 3, ("1","14416.28","14,416.28")),
        ]:
            obj = json.loads((ROT/(sid+"-p1-rotated-cw90.json")).read_text(encoding="utf8"))
            rows, _ = reconstruct(obj)
            self.assertEqual(len(rows), expected_count)
            self.assertEqual((rows[0]["quantity"], rows[0]["unit_price"], rows[0]["amount"]), expected_first)
            self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
        obj = json.loads((ROT/"F3277-p1-rotated-cw90.json").read_text(encoding="utf8"))
        rows, _ = reconstruct(obj)
        self.assertFalse(rows)
        self.assertTrue(any("63000.00" in x for x in obj["rec_texts"]))
        self.assertTrue(any("97000.00" in x for x in obj["rec_texts"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
