"""New-source cohort regressions from real cached OCR and native PDF."""
import json, sqlite3, sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from run_pdf_corpus_full import DATA

DB=DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"


def load_page(sid,page=1):
    c=sqlite3.connect(f"file:{DB.as_posix()}?mode=ro",uri=True)
    try:
        x=c.execute("""select status,method,ocr_json from machine_page_checkpoint
                       where source_id=? and page_number=?""",(sid,page)).fetchone()
        assert x is not None,sid
    finally:c.close()
    return x


class Fresh100QA(unittest.TestCase):
    def test_opposite_scan_orientations_are_not_interchangeable(self):
        x=load_page("F3174")
        self.assertIn("CW270",x[1])
        d=json.loads(Path(x[2]).read_text(encoding="utf8"))
        rows,_=reconstruct(d)
        self.assertEqual(len(rows),8)
        self.assertEqual((rows[0]["item_name"],rows[0]["quantity"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("镀锌方钢(槽钢)","55.00","188.5","10367.50"))
        self.assertTrue(all(r["arithmetic_status"]=="PASS" and r["binding_status"]=="REVIEW_REQUIRED" for r in rows))
        self.assertEqual(sum(__import__("decimal").Decimal(r["amount"]) for r in rows),__import__("decimal").Decimal("33660.60"))

    def test_scanned_cleaning_frequency_fee(self):
        rows,_=reconstruct(json.loads(Path(load_page("F3359")[2]).read_text(encoding="utf8")))
        self.assertEqual(len(rows),2)
        self.assertEqual([(r["item_name"],r["unit"],r["quantity"],r["unit_price"],r["amount"])
                          for r in rows],
                         [("B座","次","1","25644.20","25644.20"),
                          ("C座","次","1","5551.80","5551.80")])
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_annual_service_unit_is_not_a_one_off_unit(self):
        rows,_=reconstruct(json.loads(Path(load_page("F3387")[2]).read_text(encoding="utf8")))
        self.assertEqual(len(rows),2)
        self.assertEqual([r["unit"] for r in rows],["台/年","台/年"])
        self.assertEqual([r["amount"] for r in rows],["31500","10000"])
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_bilingual_price_amount_and_Ea_unit(self):
        rows,_=reconstruct(json.loads(Path(load_page("F2882")[2]).read_text(encoding="utf8")))
        self.assertEqual(len(rows),2)
        self.assertEqual([r["unit"] for r in rows],["Ea","Ea"])
        self.assertEqual([r["unit_price"] for r in rows],["¥6,210.00","¥1,000.00"])
        self.assertEqual([r["amount"] for r in rows],["¥6,210.00","¥1,000.00"])
        self.assertTrue(all(r["arithmetic_status"]=="PASS" for r in rows))

    def test_repeated_grid_evidence_for_shifted_unit_quantity_header(self):
        rows,issues=reconstruct(json.loads(Path(load_page("F3412")[2]).read_text(encoding="utf8")))
        self.assertEqual(len(rows),10)
        self.assertEqual((rows[0]["item_name"],rows[0]["quantity"],rows[0]["unit"],
                          rows[0]["unit_price"],rows[0]["amount"]),
                         ("减速机拆检吊装","1","项","1600","1600"))
        self.assertTrue(all("OCR_QUANTITY_UNIT_HEADER_POSITION_CORRECTED_BY_REPEATED_GRID"
                            in r["evidence"]["issues"] for r in rows))
        self.assertEqual(issues,[])  # all 10 printed maintenance rows now reconstructed
        self.assertEqual(rows[2]["amount"],"340")
        self.assertEqual(rows[3]["amount"],"360")

    def test_english_only_header_survives_loss_of_chinese_header_row(self):
        # Real bilingual quote OCR, with only the duplicated Chinese
        # HEADER tokens withheld; the observed English printed row remains.
        data=json.loads(Path(load_page("F2882")[2]).read_text(encoding="utf8"))
        for idx in range(32,41):
            data["rec_texts"][idx]=""
        rows,issues=reconstruct(data)
        self.assertEqual(len(rows),2)
        self.assertEqual([r["unit"] for r in rows],["Ea","Ea"])
        self.assertEqual([r["amount"] for r in rows],["¥6,210.00","¥1,000.00"])
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_auto_orientation_selection_unique_winner(self):
        from run_pdf_corpus_full import choose_orientation_candidate
        self.assertEqual(choose_orientation_candidate({0:(0,0),90:(0,0),270:(8,8)})[0],270)
        self.assertEqual(choose_orientation_candidate({0:(0,0),90:(2,6),270:(0,0)})[0],90)
        self.assertEqual(choose_orientation_candidate({0:(0,0),90:(1,1),270:(0,0)})[0],0)
        self.assertEqual(choose_orientation_candidate({0:(0,0),90:(2,2),270:(2,2)})[0],0)

    def test_other_sideways_scan_keeps_rounding_issues_in_review(self):
        x=load_page("F3195")
        self.assertIn("CW90",x[1])
        d=json.loads(Path(x[2]).read_text(encoding="utf8"))
        rows,_=reconstruct(d)
        self.assertEqual(len(rows),6)
        self.assertEqual([r["arithmetic_status"] for r in rows],
                         ["MISMATCH","MISMATCH","MISMATCH","MISMATCH","PASS","PASS"])
        self.assertEqual(rows[0]["unit"],"m2")
        self.assertEqual(rows[0]["quantity"],"19.78")
        self.assertEqual(rows[0]["amount"],"1582.08")
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))


if __name__=="__main__":unittest.main(verbosity=2)
