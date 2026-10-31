"""Seen-source V5 regression, explicit factors, missing-cell rejection, OCR cache."""
from __future__ import annotations
import csv,json,hashlib,sys,unittest,sqlite3
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from pdf_ocr_v5_specialized import annual_service_multifactor,facade_safety_single_item,\
 standalone_maintenance_without_unit,untaxed_multirate_equipment_no_unit
from run_pdf_corpus_full import ROOT,DATA,run_page,has_minimum_price_fields

PAGECSV=DATA/"blind100-repair-v3-20261016/qa-reports/v3-residual-priced-review.csv"
INDEX={(r["source_id"],int(r["page"])):r
       for r in csv.DictReader(PAGECSV.open(encoding="utf-8-sig",newline=""))}
ORIGINAL=DATA/"full-corpus-machine-01/machine-drafts.sqlite3"

def case(sid,page=1):
    return json.loads(Path(INDEX[(sid,page)]["original_ocr_json"]).read_text(encoding="utf8"))

class V5Tests(unittest.TestCase):
    def test_facade_explicit_source_fields(self):
        rows,n=reconstruct(case("F3315",2))
        self.assertEqual(n,[])
        self.assertEqual(len(rows),1)
        r=rows[0]
        self.assertEqual(r["item_name"],"A座外立面石材幕墙安全检测")
        self.assertEqual((r["unit"],r["quantity"],r["unit_price"],r["amount"]),
                         ("平米","2544.37","16.5","41982.11"))
        self.assertEqual(r["arithmetic_status"],"PASS")
        self.assertTrue(has_minimum_price_fields(r))
        self.assertEqual(r["evidence"]["price_basis"],"EXCLUDING_TAX_INSPECTION_RATE")

    def test_facade_without_unit_header_rejects(self):
        d=case("F3315",2)
        d["rec_texts"]=["" if t=="单位" else t for t in d["rec_texts"]]
        rows,_=facade_safety_single_item(d)
        self.assertEqual(rows,[])

    def test_facade_damaged_amount_must_not_infer(self):
        d=case("F3315",2)
        d["rec_texts"]=["41982" if t=="41982.11" else t for t in d["rec_texts"]]
        rows,_=facade_safety_single_item(d)
        self.assertEqual(rows,[])

    def test_annual_page1_six_source_proved_factors(self):
        rows,issues=reconstruct(case("F3518",1))
        self.assertEqual(len(rows),6)
        self.assertEqual(sum(int(r["amount"]) for r in rows),22276)
        self.assertEqual(rows[0]["item_name"],"地下化粪井检查")
        ev=rows[0]["evidence"]
        self.assertEqual((ev["printed_facility_count"],ev["printed_annual_visits"],
                          ev["printed_single_visit_rate"],ev["printed_annual_total"]),
                          ("3","12","70","2520"))
        self.assertEqual(ev["source_multi_factor_check"],"PASS")
        self.assertTrue(all(r["unit"] is None and r["quantity"] is None
                     and r["arithmetic_status"]=="NOT_EVALUATED"
                     and not has_minimum_price_fields(r) for r in rows))
        self.assertTrue(any(x["reason"]=="ANNUAL_PRINTED_FACTOR_MISSING" for x in issues))

    def test_annual_page2_requires_actual_previous_ocr(self):
        rows,notes=annual_service_multifactor(case("F3518",2))
        self.assertEqual(rows,[])
        continued,n=annual_service_multifactor(case("F3518",2),
                                               header_ocr=case("F3518",1))
        self.assertEqual(len(continued),5)
        self.assertEqual(sum(int(r["amount"]) for r in continued),18600)
        self.assertTrue(continued[0]["item_name"].startswith("室外污水井"))
        self.assertTrue(all(not has_minimum_price_fields(r) for r in continued))

    def test_annual_no_calculated_missing_cells(self):
        d=case("F3518",1)
        d["rec_texts"]=["" if t=="2520" else t for t in d["rec_texts"]]
        rows,_=annual_service_multifactor(d)
        self.assertFalse(any(r["amount"]=="2520" for r in rows))

    def test_annual_no_rate_without_full_head(self):
        d=case("F3518",1)
        d["rec_texts"]=["" if t=="年次" else t for t in d["rec_texts"]]
        rows,_=annual_service_multifactor(d)
        self.assertEqual(rows,[])

    def test_annual_rate_distinct_from_facility_count(self):
        r,_=annual_service_multifactor(case("F3518",2),
                                      header_ocr=case("F3518",1))
        self.assertEqual(len(r),5)
        self.assertEqual(r[0]["unit_price"],"30")
        self.assertEqual(r[0]["amount"],"1740")
        self.assertEqual(r[0]["evidence"]["printed_facility_count"],"58")
        self.assertEqual(r[0]["evidence"]["printed_annual_visits"],"1")

    def test_rotary_door_untaxed_maintenance_without_unit(self):
        rows,notes=reconstruct(case("F3154"))
        self.assertEqual(len(rows),1)
        r=rows[0]
        self.assertEqual((r["item_name"],r["unit"],r["quantity"],r["unit_price"],r["amount"]),
            ("旋转门维保",None,"2","9000","18000.00"))
        self.assertEqual(r["arithmetic_status"],"PASS")
        self.assertFalse(has_minimum_price_fields(r))
        self.assertIn("UNIT_NOT_PRINTED_NO_ASSUMED_PER_YEAR_OR_PER_DOOR",r["evidence"]["issues"])

    def test_rotary_door_amount_damage_reject(self):
        d=case("F3154")
        d["rec_texts"]=["1800" if t=="18000.00" else t for t in d["rec_texts"]]
        rows,_=standalone_maintenance_without_unit(d)
        self.assertEqual(rows,[])

    def test_multirate_equipment_five_evidence_lines(self):
        rows,notes=reconstruct(case("F1519"))
        self.assertEqual(notes,[])
        self.assertEqual(len(rows),5)
        self.assertEqual([r["item_name"] for r in rows],
            ["联络开关","联络开关","冷冻机组开关","主进开关","联络开关"])
        self.assertEqual(sum(int(float(r["amount"])) for r in rows),943849)
        self.assertTrue(all(r["unit"] is None and
                            not has_minimum_price_fields(r) and
                            r["arithmetic_status"]=="PASS" and
                            r["evidence"]["composite_component_sum_check"]=="PASS"
                            for r in rows))

    def test_multirate_equipment_no_price_guess(self):
        d=case("F1519")
        d["rec_texts"]=["" if t=="主材单价" else t for t in d["rec_texts"]]
        rows,_=untaxed_multirate_equipment_no_unit(d)
        self.assertEqual(rows,[])
        d=case("F1519")
        d["rec_texts"]=["1187" if t=="118778.00" else t for t in d["rec_texts"]]
        rows,_=untaxed_multirate_equipment_no_unit(d)
        self.assertEqual(rows,[])

    def test_pipeline_continuation_provenance_read_only(self):
        with sqlite3.connect(ORIGINAL.resolve().as_uri()+"?mode=ro&immutable=1",uri=True) as db:
            x=db.execute("select source_sha256 from machine_page_checkpoint where source_id='F3518' and page_number=2").fetchone()
            source_doc=db.execute("select source_path from source_documents where sha=?",(x[0],)).fetchone()
            img=db.execute("select image_path,ocr_json from machine_page_checkpoint where source_id='F3518' and page_number=2").fetchone()
            prior=db.execute("select ocr_json from machine_page_checkpoint where source_id='F3518' and page_number=1").fetchone()[0]
        source=dict(id="F3518",sha=x[0],rel=source_doc[0])
        with patch("run_pdf_corpus_full.run_ocr",return_value=(Path(img[0]),Path(img[1]),"PRESERVED_OCR")):
            out=run_page(source,2,DATA/"blind100-repair-v5-20261016",
                     {},"ocr",2.0,set(),previous_page_ocr=prior)
            noheader=run_page(source,2,DATA/"blind100-repair-v5-20261016",
                     {},"ocr",2.0,set(),previous_page_ocr=None)
        self.assertEqual(len(out["rows"]),5)
        self.assertEqual(len(noheader["rows"]),0)
        self.assertEqual(out["status"],"REVIEW_REQUIRED")
        self.assertTrue(all(r["evidence"]["prior_page_ocr_sha256"]==
                    hashlib.sha256(Path(prior).read_bytes()).hexdigest() for r in out["rows"]))

    def test_stored_ocr_unchanged(self):
        ps=[Path(INDEX[sid,p]["original_ocr_json"]) for sid,p in
            (("F3315",2),("F3518",1),("F3518",2),("F1519",1),("F3154",1))]
        prior=[hashlib.sha256(p.read_bytes()).hexdigest() for p in ps]
        for sid,p in (("F3315",2),("F3518",1),("F1519",1),("F3154",1)):
            reconstruct(case(sid,p))
        self.assertEqual(prior,[hashlib.sha256(p.read_bytes()).hexdigest() for p in ps])

    def test_no_spurious_crash_on_89_ocr_sources(self):
        allpages=DATA/"full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results/pages-100-review.csv"
        count=0
        with allpages.open(encoding="utf-8-sig",newline="") as f:
            for x in csv.DictReader(f):
                if x["ocr_json"]:
                    rows,notes=reconstruct(json.loads(Path(x["ocr_json"]).read_text("utf8")))
                    self.assertIsInstance(rows,list)
                    count+=1
        self.assertEqual(count,89)

if __name__=="__main__":unittest.main(verbosity=2)
