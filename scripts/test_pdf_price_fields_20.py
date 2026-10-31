"""Regression pack for the 20 visually flagged rows from the frozen 50-row cohort.

Do not claim the checked records are human-approved; these tests only prove
machine extraction stays grounded in printed PDF/OCR text and source layout.
"""
import json,sqlite3,sys,unittest
from pathlib import Path
from decimal import Decimal
import pymupdf

sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_pdf_corpus_full import DATA,sources,safe_source
from pdf_field_binding import records_for_table
from pdf_ocr_table import reconstruct

DB=DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"

def rows_ocr(sid):
    c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    try:
        f=c.execute("""select ocr_json from machine_page_checkpoint
                       where source_id=? and page_number=1""",(sid,)).fetchone()[0]
    finally:c.close()
    return reconstruct(json.loads(Path(f).read_text(encoding="utf8")))

def rows_native(sid,page):
    src=next(s for s in sources().values() if s["id"]==sid)
    with pymupdf.open(safe_source(src["rel"])) as d:
        rows=[]
        for t in d[page-1].find_tables().tables:
            r,_=records_for_table(t.extract())
            rows.extend(r)
    return rows

class PriceFields20(unittest.TestCase):
    def test_compound_quantity_units_from_source_cell(self):
        r=rows_native("F3041",1)
        self.assertEqual([(x["unit"],x["quantity"],x["unit_price"],x["amount"]) for x in r],
                         [("盘","3","225","675"),("台","1","1500","1500")])
        self.assertTrue(all(x["evidence"]["unit_binding_basis"]=="PRINTED_QUANTITY_CELL_NUMBER_AND_UNIT"
                            and x["evidence"]["original_quantity_cell"] in ("3盘","1台")
                            for x in r))

    def test_service_heading_explicit_count_unit(self):
        a=rows_native("F3308",1)
        b=rows_native("F3308",2)
        self.assertEqual([(x["unit"],x["quantity"],x["amount"]) for x in a+b],
                         [("台","5","40000.00"),("台","2","5600.00")])
        self.assertTrue(all(x["evidence"]["unit_binding_basis"]=="PRINTED_QUANTITY_HEADER_台数" for x in a+b))

    def test_no_quoted_cost_for_blank_lead_purchase(self):
        a,errors=rows_ocr("F1562")
        self.assertEqual(len(a),1)
        self.assertEqual(a[0]["amount"],"15000")
        self.assertTrue(errors)
        self.assertFalse(any("铅块采购" in x["item_name"] for x in a))

    def test_photo_stamped_amount_mismatch_kept_review(self):
        a,_=rows_ocr("F3427")
        r=next(x for x in a if x["item_name"]=="镀锌铁管")
        self.assertEqual((r["quantity"],r["unit_price"],r["amount"]),
                         ("150","¥8.85","182750"))
        self.assertEqual(r["arithmetic_status"],"MISMATCH")
        self.assertEqual(r["binding_status"],"REVIEW_REQUIRED")

    def test_stamped_non_numeric_total_not_silently_approved(self):
        a,_=rows_ocr("F3438")
        r=a[0]
        self.assertEqual(r["arithmetic_status"],"INVALID_NUMBER")
        self.assertEqual(r["binding_status"],"REVIEW_REQUIRED")

    def test_etctable_remarks_not_in_amount(self):
        a,_=rows_ocr("F3191")
        self.assertEqual(len(a),3)
        self.assertEqual([x["amount"] for x in a],["32,500.00","5,000.00","3,500.00"])
        self.assertEqual([x["quantity"] for x in a],["5","5","1"])
        self.assertTrue(all(x["arithmetic_status"]=="PASS" for x in a))

    def test_install_remarks_appended_to_amount_are_split_only_with_evidence(self):
        a,_=rows_ocr("F1479")
        self.assertEqual(len(a),8)
        self.assertEqual([x["amount"] for x in a[:6]],
                         ["3000","2000","3000","5000","800","400"])
        self.assertTrue(all(x["evidence"]["compound_amount_evidence"] is not None for x in a[:6]))
        self.assertTrue(all(x["evidence"]["compound_amount_evidence"]["suffix"]=="安装+材料" for x in a[:6]))

    def test_last_filter_row_before_final_total(self):
        a,_=rows_ocr("F3267")
        self.assertEqual(len(a),31)
        self.assertEqual((a[-1]["quantity"],a[-1]["unit_price"],a[-1]["amount"]),
                         ("9","81","729"))
        self.assertEqual(a[-1]["arithmetic_status"],"PASS")

    def test_item_summary_boundaries(self):
        for sid,item,amount in [("F1559","措施费","9000"),("F1500","施工措施费","1000")]:
            a,_=rows_ocr(sid)
            r=next(x for x in a if x["item_name"]==item)
            self.assertEqual(r["amount"],amount)
            self.assertEqual(r["arithmetic_status"],"PASS")
            self.assertFalse(any(x in r["item_name"] for x in ("小计","税费","管理费","质保")))

    def test_multiline_controller_repair_is_amount_only(self):
        a,_=rows_ocr("F3302")
        self.assertEqual(len(a),4)
        self.assertEqual([x["amount"] for x in a],["16500","3500","11000","5000"])
        for arow,phrase in zip(a,["CPU维修","操作系统维修","集成主板维修","供电模块维修"]):
            self.assertIn(phrase,arow["item_name"].replace(" ",""))
            self.assertIsNone(arow["unit_price"])
            self.assertEqual(arow["arithmetic_status"],"NOT_EVALUATED")
            self.assertEqual(arow["evidence"]["record_type"],"AMOUNT_ONLY")

    def test_second_camera_amount_recovered_but_first_not_guessed(self):
        a,_=rows_ocr("F3039")
        self.assertEqual(len(a),2)
        self.assertIsNone(a[0]["amount"])
        self.assertEqual(a[1]["amount"],"13509.2")
        self.assertEqual(a[1]["arithmetic_status"],"PASS")

    def test_existing_service_and_scan_regressions_preserved(self):
        r,_=rows_ocr("F3474")
        self.assertEqual(len(r),15)
        r,_=rows_ocr("F3412")
        self.assertEqual(len(r),10)
        r,_=rows_ocr("F2882")
        self.assertEqual(len(r),2)

if __name__=="__main__":
    unittest.main(verbosity=2)
