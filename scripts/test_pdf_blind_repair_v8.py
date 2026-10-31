"""F3115 V8, rotated multi-factor annual service price-table evidence tests."""
from __future__ import annotations
import copy,hashlib,json,sqlite3,sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent))
from run_pdf_corpus_full import DATA,run_page,scored_orientation_candidate,\
 choose_orientation_candidate,has_minimum_price_fields
from pdf_ocr_table import reconstruct
from pdf_ocr_v8_rotated_annual import annual_grid_by_printed_ordinals

BLIND=DATA/"full-corpus-machine-01"
V3=DATA/"blind100-repair-v3-20261016/qa-reports/rotated-ocr"
ROT90=V3/"F3115-p1-rotated-cw90.json"
ROT270=V3/"F3115-p1-rotated-cw270.json"
ORIGINAL=BLIND/"ocr-json/b2bb4006e75d6acd82dc-p00001.json"
def payload(p):return json.loads(p.read_text("utf8"))

class F3115RotatedTests(unittest.TestCase):
    def test_source_15_printed_factor_rows_sum_to_original_subtotal(self):
        rows,notes=reconstruct(payload(ROT90))
        self.assertEqual(notes,[])
        self.assertEqual(len(rows),15)
        self.assertEqual(sum(int(r["amount"]) for r in rows),53020)
        self.assertTrue(all(r["evidence"]["independent_source_multifactor_arithmetic"]=="PASS"
                            and r["evidence"]["printed_source_subtotal"]=="53020"
                            for r in rows))
        self.assertEqual([r["group_index"] for r in rows],[0]*5+[1]*5+[2]*5)

    def test_all_rows_have_three_printed_factors_not_synthetic_q(self):
        rows,_=reconstruct(payload(ROT90))
        self.assertTrue(all(r["quantity"] is None and r["unit"] is None and
           r["arithmetic_status"]=="NOT_EVALUATED" and r["binding_status"]=="REVIEW_REQUIRED"
           and not has_minimum_price_fields(r) for r in rows))
        self.assertEqual([int(r["evidence"]["printed_facility_count"]) for r in rows],
           [3,7,1,1,42,5,33,1,1,58,3,17,2,2,28])
        self.assertEqual([int(r["evidence"]["printed_annual_visits"]) for r in rows],
           [12,12,4,2,1,12,12,4,2,1,12,12,4,2,1])

    def test_three_building_subtotals_and_item_names(self):
        rows,_=reconstruct(payload(ROT90))
        self.assertEqual([sum(int(r["amount"]) for r in rows[n:n+5]) for n in (0,5,10)],
                         [10720,23800,18500])
        self.assertTrue(rows[4]["item_name"].endswith("雨水管道检查"))
        self.assertEqual(rows[5]["item_name"],"地下化粪井检查")
        self.assertTrue(rows[14]["item_name"].startswith("室外污水井"))
        self.assertEqual([r["evidence"]["source_building_group"] for r in rows[::5]],
                         ["A座","B座","C座"])

    def test_bad_annually_printed_amount_does_not_infer(self):
        d=payload(ROT90)
        d["rec_texts"]=["253" if s=="2520" else s for s in d["rec_texts"]]
        self.assertEqual(annual_grid_by_printed_ordinals(d)[0],[])

    def test_missing_facility_fails_all(self):
        d=payload(ROT90)
        d["rec_texts"]=["" if j==24 else v for j,v in enumerate(d["rec_texts"])]
        rows,notes=annual_grid_by_printed_ordinals(d)
        self.assertEqual(rows,[])
        self.assertTrue(any("FACILITY" in str(n).upper() for n in notes))

    def test_wrong_annual_subtotal_rejected(self):
        d=payload(ROT90)
        d["rec_texts"]=["5302" if x=="53020" else x for x in d["rec_texts"]]
        self.assertEqual(annual_grid_by_printed_ordinals(d)[0],[])

    def test_corrupt_ordinals_rejected(self):
        d=payload(ROT90)
        d["rec_texts"][57]="9"
        self.assertEqual(annual_grid_by_printed_ordinals(d)[0],[])

    def test_missing_three_factor_heading_rejected(self):
        d=payload(ROT90)
        d["rec_texts"]=["" if x=="年次数" else x for x in d["rec_texts"]]
        self.assertEqual(annual_grid_by_printed_ordinals(d)[0],[])

    def test_wrong_source_building_marker_rejected(self):
        d=payload(ROT90)
        d["rec_texts"]=["" if x=="B座" else x for x in d["rec_texts"]]
        self.assertEqual(annual_grid_by_printed_ordinals(d)[0],[])

    def test_correct_orientation_score_strong_only_90(self):
        scores={}
        for angle,p in ((0,ORIGINAL),(90,ROT90),(270,ROT270)):
            score,rows,notes=scored_orientation_candidate(payload(p))
            scores[angle]=score
        self.assertEqual(scores,{0:(0,0),90:(15,15),270:(0,0)})
        self.assertEqual(choose_orientation_candidate(scores)[0],90)

    def test_run_page_auto_orientation_uses_frozen_90_cache(self):
        with sqlite3.connect(BLIND/"machine-drafts.sqlite3") as db:
            sha,source_path=db.execute("select sha,source_path from source_documents where primary_source_id='F3115'").fetchone()
            image=db.execute("select image_path from machine_page_checkpoint where source_id='F3115'").fetchone()[0]
        source=dict(id="F3115",sha=sha,rel=source_path)
        mapping={0:(Path(image),ORIGINAL,"FROZEN_UNROTATED_OCR"),
                 90:(ROT90.with_suffix(".jpg"),ROT90,"FROZEN_ROTATED_OCR90"),
                 270:(ROT270.with_suffix(".jpg"),ROT270,"FROZEN_ROTATED_OCR270")}
        with patch("run_pdf_corpus_full.run_ocr",side_effect=lambda *a,**kw:mapping[kw.get("rotation",0)]):
            out=run_page(source,1,DATA/"blind100-repair-v8-20261016",
                          {},"ocr",2.0,set(),auto_orient=True)
        self.assertEqual(out["status"],"REVIEW_REQUIRED")
        self.assertEqual(len(out["rows"]),15)
        self.assertTrue(all(r["evidence"]["ocr_rotation_degrees_clockwise"]==90 for r in out["rows"]))
        self.assertIn("AUTO_OCR_ORIENTATION_SELECTED_CW90",out["review_reason"])

    def test_source_ocr_hashes_unmodified(self):
        files=[ORIGINAL,ROT90,ROT270]
        hashes=[hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        reconstruct(payload(ROT90))
        self.assertEqual(hashes,[hashlib.sha256(p.read_bytes()).hexdigest() for p in files])

if __name__=="__main__":unittest.main(verbosity=2)
