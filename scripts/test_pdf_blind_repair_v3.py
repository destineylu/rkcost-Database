"""Second-batch post-blind layout recovery tests, using preserved OCR only.

Seen 100-page cohort: never report this as a new blind result.
"""
from __future__ import annotations
import csv,copy,hashlib,json,sys,unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from pdf_field_binding import UNIT_RE
from run_pdf_corpus_full import scored_orientation_candidate,choose_orientation_candidate,has_minimum_price_fields

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
MAIN=DATA/"full-corpus-machine-01"
PAGES=MAIN/"qa-reports/blind-100-frozen-20261015/evaluation-results/pages-100-review.csv"
RECORDS=list(csv.DictReader(PAGES.open(encoding="utf-8-sig",newline="")))
ROTATED=MAIN/"qa-reports/rotated-ocr/F3272-p1-rotated-cw270.json"

def page(sid,n=1):
    r=next(r for r in RECORDS if r["source_id"]==sid and int(r["page"])==n)
    return json.loads(Path(r["ocr_json"]).read_text(encoding="utf8"))

class LayoutRepairV3(unittest.TestCase):
    def test_detect_unit_is_source_enumerated(self):
        self.assertTrue(UNIT_RE.fullmatch("点"))

    def test_multirow_detection_table_page1(self):
        rows,notes=reconstruct(page("F3357",1))
        self.assertEqual(len(rows),4)
        self.assertEqual([x["item_name"] for x in rows],
            ["楼顶平台","电梯机房","中控室","配电室"])
        self.assertEqual([x["amount"] for x in rows],
            ["1400.00","200.00","200.00","200.00"])
        self.assertEqual(sum(float(x["amount"]) for x in rows),2000.0)
        self.assertTrue(all(x["unit"]=="点" and x["unit_price"]=="20"
                            and x["arithmetic_status"]=="PASS" and
                            x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_multirow_detection_two_independent_subtables(self):
        rows,notes=reconstruct(page("F3357",2))
        self.assertEqual(len(rows),13)
        self.assertEqual(rows[0]["item_name"],"楼顶平台")
        self.assertEqual(rows[0]["quantity"],"180")
        self.assertEqual(rows[7]["item_name"],"南楼平台")
        self.assertEqual(rows[7]["quantity"],"36")
        self.assertEqual(sum(float(x["amount"]) for x in rows[:7]),5820.0)
        self.assertEqual(sum(float(x["amount"]) for x in rows[7:]),2000.0)
        self.assertTrue(all(x["evidence"]["source_price_basis"]=="DETECTION_POINT_FEE" for x in rows))
        self.assertTrue(all(has_minimum_price_fields(x) for x in rows))

    def test_detection_no_rates_in_summary_sections(self):
        rows,_=reconstruct(page("F3357",1))
        self.assertFalse(any(x["item_name"] in ("A座","B座","C座","合计") for x in rows))
        self.assertFalse(any(x["amount"]=="9820.00" for x in rows))

    def test_detection_requires_printed_formula(self):
        d=page("F3357",1)
        idx=next(i for i,t in enumerate(d["rec_texts"]) if t=="20×70")
        d["rec_texts"][idx]="GARBLED"
        rows,_=reconstruct(d)
        self.assertEqual(len(rows),3)
        self.assertFalse(any(r["item_name"]=="楼顶平台" for r in rows))

    def test_detection_requires_all_multilevel_headers(self):
        d=page("F3357",1)
        d["rec_texts"]=["" if t=="检测" else t for t in d["rec_texts"]]
        rows,_=reconstruct(d)
        self.assertFalse(any(r["evidence"].get("record_type")=="POINT_DETECTION_SERVICE_PRICE" for r in rows))

    def test_detection_does_not_invent_corrupt_amount(self):
        d=page("F3357",1)
        idx=next(i for i,t in enumerate(d["rec_texts"]) if t=="1400.00")
        d["rec_texts"][idx]="140"
        rows,_=reconstruct(d)
        self.assertFalse(any(r["item_name"]=="楼顶平台" for r in rows))

    def test_rotated_equipment_conservative_four_service_lines(self):
        original=json.loads(ROTATED.read_text(encoding="utf8"))
        rows,notes=reconstruct(original)
        self.assertEqual(len(rows),4)
        self.assertEqual([r["item_name"] for r in rows],
            ["稳压罐补气","拆装施工费","稳压罐补气","拆装施工费"])
        self.assertEqual([r["unit_price"] for r in rows],
            ["200.00","1800.00","200.00","1400.00"])
        self.assertTrue(all(r["arithmetic_status"]=="PASS"
                            and r["binding_status"]=="REVIEW_REQUIRED"
                            and r["evidence"]["parent_equipment_mapping"]=="REQUIRES_VISUAL_GROUP_REVIEW"
                            for r in rows))
        self.assertFalse(any(r["unit_price"] in ("5980.00","3120.00") for r in rows))

    def test_auto_orientation_currently_selects_270(self):
        d=page("F3272")
        original_score,_,_=scored_orientation_candidate(d)
        rot=json.loads(ROTATED.read_text(encoding="utf8"))
        rot_score,_,_=scored_orientation_candidate(rot)
        self.assertEqual(original_score,(0,0))
        self.assertEqual(rot_score,(4,4))
        chosen,why=choose_orientation_candidate({0:original_score,90:(0,0),270:rot_score})
        self.assertEqual(chosen,270)

    def test_rotated_requires_original_column_and_arithmetic(self):
        d=json.loads(ROTATED.read_text(encoding="utf8"))
        d["rec_texts"]=["" if t=="单价（元）" else t for t in d["rec_texts"]]
        rows,_=reconstruct(d)
        self.assertEqual(len(rows),0)
        d=json.loads(ROTATED.read_text(encoding="utf8"))
        pos=next(i for i,t in enumerate(d["rec_texts"]) if t=="1800.00")
        d["rec_texts"][pos]="180"  # unique matching printed amount loses confidence
        rows,_=reconstruct(d)
        self.assertFalse(any(r["unit_price"]=="1800.00" for r in rows))

    def test_bad_orientation_original_unstructured(self):
        rows,_=reconstruct(page("F3272"))
        self.assertEqual(rows,[])

    def test_severe_garbled_F3115_not_fabricated(self):
        for p in [page("F3115")]+[
              json.loads(p.read_text(encoding="utf8")) for p in
              sorted((DATA/"blind100-repair-v3-20261016/qa-reports/rotated-ocr").glob("F3115*.json"))]:
            rows,issues=reconstruct(p)
            self.assertFalse(any(has_minimum_price_fields(x) for x in rows))

    def test_all_89_source_ocr_pages_still_replay(self):
        for p in RECORDS:
            if p["ocr_json"]:
                rows,notes=reconstruct(json.loads(Path(p["ocr_json"]).read_text(encoding="utf8")))
                self.assertIsInstance(rows,list)

    def test_cache_integrity_and_no_approval(self):
        files=[ROTATED]+[Path(next(p for p in RECORDS
                         if p["source_id"]==s and int(p["page"])==n)["ocr_json"])
                          for s,n in [("F3357",1),("F3357",2),("F3272",1)]]
        old={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
        reconstruct(page("F3357",1))
        reconstruct(json.loads(ROTATED.read_text(encoding="utf8")))
        self.assertEqual(old,{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files})

if __name__=="__main__":
    unittest.main(verbosity=2)
