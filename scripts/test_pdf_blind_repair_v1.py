"""Repair-phase regression: real frozen 100-page evidence.

These 100 pages are now *seen* regression input. They are NOT a new blind
score. No business price database access/writes; OCR bytes remain untouched.
"""
from __future__ import annotations
import csv,json,hashlib,unittest,sys,copy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from pdf_field_binding import role
from run_pdf_corpus_full import has_minimum_price_fields

ROOT=Path(__file__).resolve().parents[1]
QA=ROOT/"data/pdf-corpus-full-completion-01/full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results"
PAGE_ROWS=list(csv.DictReader((QA/"pages-100-review.csv").open(encoding="utf-8-sig",newline="")))

def replay(sid,page=1):
    r=next(r for r in PAGE_ROWS if r["source_id"]==sid and int(r["page"])==page)
    assert Path(r["ocr_json"]).is_file()
    raw=Path(r["ocr_json"]).read_bytes()
    return reconstruct(json.loads(raw.decode("utf8"))),hashlib.sha256(raw).hexdigest()

class BlindRepairV1(unittest.TestCase):
    def test_composite_header_not_doubled(self):
        self.assertIsNone(role("综合单价组成明细"))
        self.assertIsNone(role("单位：元"))
        self.assertEqual(role("合计单价"),"unit_price")

    def test_multi_column_composite_f3529_page1(self):
        (rows,notes),_=replay("F3529",1)
        self.assertEqual(len(rows),22)
        self.assertEqual(notes,[])
        self.assertEqual(rows[0]["unit_price"],"38.94")
        self.assertEqual(rows[0]["quantity"],"1")
        self.assertIsNone(rows[0]["amount"])
        self.assertEqual(rows[0]["evidence"]["record_type"],"COMPOSITE_PRICE")
        self.assertEqual(rows[0]["binding_status"],"REVIEW_REQUIRED")

    def test_multi_column_composite_f3529_page2(self):
        (rows,notes),_=replay("F3529",2)
        self.assertEqual(len(rows),12)
        self.assertEqual(rows[0]["unit_price"],"203.83")
        self.assertEqual(rows[0]["unit"],"个")
        self.assertIsNone(rows[0]["amount"])
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_item_name_not_left_group_column_f3521(self):
        (rows,_),_=replay("F3521")
        self.assertEqual(len(rows),13)
        self.assertEqual(rows[3]["item_name"],"电动密闭风阀阀体采购")
        self.assertEqual(rows[10]["item_name"],"DDC箱采购")
        self.assertEqual(rows[10]["unit_price"],"1380")
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_quantity_unit_combined_supplier_quote(self):
        (rows,_),_=replay("F2957",2)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["item_name"],"KIT传动联轴器#93/#93")
        self.assertEqual(rows[0]["quantity"],"1.000")
        self.assertEqual(rows[0]["unit"],"套")
        self.assertEqual(rows[0]["unit_price"],"4,941.26")
        self.assertEqual(rows[0]["amount"],"4,941.26")
        self.assertEqual(rows[0]["arithmetic_status"],"PASS")

    def test_unit_rate_only_recovery_requires_no_invented_quantity(self):
        for sid in ("F1535","F1532"):
            (rows,_),_=replay(sid)
            self.assertEqual(len(rows),2)
            self.assertEqual([r["unit_price"] for r in rows],
                             ["153.00","136.00"] if sid=="F1535" else ["153","136"])
            self.assertTrue(all(r["quantity"] is None and r["amount"] is None
                                and r["evidence"]["record_type"]=="UNIT_RATE_ONLY"
                                and r["binding_status"]=="REVIEW_REQUIRED"
                                and not has_minimum_price_fields(r) for r in rows))

    def test_no_composite_when_heading_omitted(self):
        row=next(r for r in PAGE_ROWS if r["source_id"]=="F1535")
        data=json.loads(Path(row["ocr_json"]).read_text(encoding="utf8"))
        data["rec_texts"]=["" if t=="合计单价" else t for t in data["rec_texts"]]
        records,_=reconstruct(data)
        self.assertFalse(any(x["evidence"].get("record_type")=="UNIT_RATE_ONLY" for x in records))

    def test_no_composite_when_qty_header_present(self):
        row=next(r for r in PAGE_ROWS if r["source_id"]=="F1532")
        data=json.loads(Path(row["ocr_json"]).read_text(encoding="utf8"))
        # deliberately introduce a source-row quantity header where none
        # exists; the specialized per-unit evidence must be blocked.
        data["rec_texts"]=data["rec_texts"]+["数量"]
        data["rec_boxes"]=data["rec_boxes"]+[[1600,270,1680,310]]
        rec,_=reconstruct(data)
        self.assertFalse(any(x["evidence"].get("record_type")=="UNIT_RATE_ONLY" for x in rec))

    def test_multiline_name_gap_never_reassigns_amount(self):
        (rows,_),_=replay("F3541",1)
        self.assertEqual(len(rows),9)
        fifth=next(r for r in rows if r["unit_price"]=="35000")
        sixth=next(r for r in rows if r["unit_price"]=="11246.1")
        self.assertNotIn("安全岛",fifth["item_name"])
        self.assertTrue(sixth["item_name"].startswith("B座B3层安全岛的拆"))
        self.assertEqual(fifth["amount"],"35000700")  # preserve stamp damage
        self.assertIsNone(sixth["amount"])
        self.assertIn("OCR_NAME_ROW_BOUNDARY_FROM_PRINTED_SERIAL_AND_SPATIAL_GAP",fifth["evidence"]["issues"])

    def test_summary_not_independent_priced_item_and_stamped_amount_not_invented(self):
        (rows,_),_=replay("F3057",1)
        self.assertEqual(len(rows),34)
        self.assertFalse(any(r["item_name"].endswith("合计") for r in rows))
        seven=next(r for r in rows if r["item_name"]=="七层空调新风风道清洗服务" and
                   r["quantity"]=="1396")
        self.assertEqual(seven["amount"],"307")
        self.assertEqual(seven["arithmetic_status"],"MISMATCH")
        self.assertIn("OCR_AMOUNT_POSSIBLY_TRUNCATED_NO_AUTO_CORRECTION",seven["evidence"]["issues"])

    def test_maintenance_stamp_truncation_not_computed_as_value(self):
        (rows,_),_=replay("F1568",1)
        r=next(row for row in rows if row["unit_price"]=="35.25")
        self.assertEqual(r["amount"],"387")
        self.assertEqual(r["arithmetic_status"],"MISMATCH")
        self.assertIn("OCR_AMOUNT_POSSIBLY_TRUNCATED_NO_AUTO_CORRECTION",r["evidence"]["issues"])

    def test_original_ocr_cache_not_changed_on_replay(self):
        for sid,page in (("F3529",1),("F3529",2),("F2957",2),
                         ("F3521",1),("F1535",1),("F1532",1)):
            row=next(x for x in PAGE_ROWS if x["source_id"]==sid and int(x["page"])==page)
            p=Path(row["ocr_json"]);before=hashlib.sha256(p.read_bytes()).digest()
            replay(sid,page)
            self.assertEqual(hashlib.sha256(p.read_bytes()).digest(),before)

    def test_all_original_ocr_replays_without_crashing(self):
        for r in PAGE_ROWS:
            if r["ocr_json"]:
                self.assertIsInstance(reconstruct(json.loads(Path(r["ocr_json"]).read_text(encoding="utf8")))[0],list)

if __name__=="__main__":unittest.main(verbosity=2)
