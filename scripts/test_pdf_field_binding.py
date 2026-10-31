"""Real-PDF regression cases for source-column binding, not arithmetic alone."""
from __future__ import annotations
import csv, sys, unittest
from pathlib import Path
import fitz
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_field_binding import records_for_table

ROOT=Path(__file__).resolve().parents[1]
QUEUE=Path(r"F:\程序\database-materials\bulk-pdf-extract-02\next-pages-queue.csv")

def rows_for(sid, page):
    with QUEUE.open(encoding="utf-8-sig",newline="") as f:
        target=next(r for r in csv.DictReader(f) if r["source_id"]==sid and int(r["page_number"])==page)
    with fitz.open(ROOT/target["source_path"]) as pdf:
        all_rows=[]
        for i,t in enumerate(pdf[page-1].find_tables().tables):
            x,_=records_for_table(t.extract(),table_index=i,bbox=list(t.bbox))
            all_rows.extend(x)
        return all_rows

class FieldBindingQA(unittest.TestCase):
    def test_quantity_price_swapped(self):
        rows=rows_for("F3032",1)
        card=next(x for x in rows if x["item_name"]=="刷卡器")
        self.assertEqual((card["unit"],card["quantity"],card["unit_price"],card["amount"]),
                         ("台","6","830","4980"))
        self.assertEqual(card["arithmetic_status"],"PASS")

    def test_brand_not_quantity_and_remarks_not_amount(self):
        row=next(x for x in rows_for("F0560",34) if "G4" in x["item_name"])
        self.assertEqual((row["quantity"],row["unit"],row["unit_price"],row["amount"]),
                         ("18","套","216",None))
        self.assertEqual(row["arithmetic_status"],"NOT_EVALUATED")
        self.assertEqual(row["brand"],"国产/优质 合规品牌")

    def test_floor_area_not_price(self):
        rows=rows_for("F0091",7)
        self.assertFalse(any((x["item_name"] or "").startswith("7层90平") for x in rows))
        self.assertEqual(set(x["vendor_or_stage"] for x in rows),{"送审金额","审定金额"})

    def test_vendor_column_context(self):
        rows=rows_for("F0687",7)
        wanted=[x for x in rows if x["item_name"]=="新风机组" and x["unit_price"]=="26533.63"]
        self.assertTrue(wanted)
        self.assertEqual(wanted[0]["vendor_or_stage"],"方能")
        self.assertTrue(all(x["vendor_or_stage"] not in (None,"UNKNOWN") for x in rows))

    def test_multi_level_header_and_negative_change(self):
        rows=rows_for("F3428",14)
        pipe=next(x for x in rows if x["item_name"]=="镀锌钢管安装")
        self.assertEqual((pipe["quantity"],pipe["unit_price"],pipe["amount"]),("27","142.1","3836.7"))
        negative=next(x for x in rows_for("F2213",10) if x["item_name"]=="配电箱")
        self.assertEqual((negative["quantity"],negative["unit_price"],negative["amount"]),
                         ("-1","2758.36","-2758.36"))
        self.assertEqual(negative["arithmetic_status"],"PASS")

    def test_fee_rate_not_quantity(self):
        rows=rows_for("F0191",11)
        self.assertTrue(rows)
        self.assertTrue(all(x["arithmetic_status"]!="PASS" for x in rows))
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_ocr_collision_degraded(self):
        rows=rows_for("F2007",11)
        oily=next(x for x in rows if "更换机油" in x["item_name"])
        self.assertEqual(oily["binding_status"],"REVIEW_REQUIRED")
        self.assertNotEqual(oily["arithmetic_status"],"PASS")

    def test_output_still_machine_only(self):
        from pdf_field_binding import records_for_table
        row=next(x for x in rows_for("F3032",1) if x["item_name"]=="刷卡器")
        self.assertEqual(row["binding_status"],"PENDING_VISUAL")
        self.assertFalse("visual_verified" in row)

if __name__=="__main__":
    unittest.main(verbosity=2)
