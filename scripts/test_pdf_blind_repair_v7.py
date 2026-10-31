"""V7 source-pixel corrections and explicit negative controls (seen cases only)."""
from __future__ import annotations
import csv,hashlib,json,sqlite3,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_v7_verified import (
    carpet_area,floor_composite_rates,stamped_equipment_rate_without_qty,
    signage_component_rates,pixel_proof)
from run_pdf_corpus_full import DATA,has_minimum_price_fields

V6=DATA/"blind100-repair-v6-20261016"
V7=DATA/"blind100-repair-v7-20261016"
AUDIT=V7/"qa-reports/source-unit-pixel-verification.json"
DB=V6/"machine-drafts-replay.sqlite3"
VERIFIED={z["source_id"]:z for z in json.loads(AUDIT.read_text("utf8"))["rows"]}
PROVIDERS={"F2886":carpet_area,"F3042":floor_composite_rates,
           "F2919":stamped_equipment_rate_without_qty,"F1307":signage_component_rates}

def source(sid):
    with sqlite3.connect(DB.resolve().as_uri()+"?mode=ro&immutable=1",uri=True) as db:
        im,ocr=db.execute("select image_path,ocr_json from machine_page_checkpoint where source_id=? and page_number=1",(sid,)).fetchone()
    imgsha=hashlib.sha256(Path(im).read_bytes()).hexdigest()
    return json.loads(Path(ocr).read_text("utf8")),im,imgsha,ocr

def invoke(sid,data=None,manifest=None):
    payload,im,sha,ocr=source(sid)
    a=VERIFIED.get(sid) if manifest is None else manifest
    return PROVIDERS[sid](payload if data is None else data,
                          image_path=im,image_sha256=sha,
                          **({"audit":a} if sid in VERIFIED else {}))

class V7Tests(unittest.TestCase):
    def test_carpet_two_printed_gross_lines(self):
        records,n=invoke("F2886")
        self.assertEqual(len(records),2,n)
        self.assertEqual([r["item_name"] for r in records],
                         ["CA-01 Milliken地毯","CA-02 免胶铺装"])
        self.assertEqual([r["unit"] for r in records],["m²","m²"])
        self.assertEqual([r["amount"] for r in records],
                         ["¥30,550.00","¥1,300.00"])
        self.assertTrue(all(r["arithmetic_status"]=="PASS" and
                       has_minimum_price_fields(r) for r in records))
        self.assertTrue(all(r["evidence"]["AI_pixel_confirmed_not_engineer_approved"]
                            for r in records))

    def test_carpet_fails_without_valid_original_image_crop(self):
        raw=source("F2886")[0]
        bad=dict(VERIFIED["F2886"],source_crop_sha256="f"*64)
        self.assertEqual(invoke("F2886",raw,bad)[0],[])
        bad=dict(VERIFIED["F2886"],human_approved=True)
        self.assertEqual(invoke("F2886",raw,bad)[0],[])

    def test_carpet_printed_amount_cannot_be_inferred(self):
        d=source("F2886")[0]
        d["rec_texts"]=["¥305" if x in ("¥30,550.00","￥30,550.00") else x for x in d["rec_texts"]]
        self.assertEqual(invoke("F2886",d)[0],[])

    def test_floor_three_independent_unit_rates_without_quantity(self):
        rows,notes=invoke("F3042")
        self.assertEqual(len(rows),3,notes)
        self.assertEqual([r["unit_price"] for r in rows],["153.00","153.00","168.00"])
        self.assertTrue(all(r["unit"]=="m²" and r["quantity"] is None and
                            r["amount"] is None and not has_minimum_price_fields(r)
                            for r in rows))
        self.assertEqual(rows[1]["item_name"],"新型网络地板(GRC)")
        self.assertTrue(all(r["arithmetic_status"]=="NOT_EVALUATED" for r in rows))

    def test_floor_no_invented_composite_from_incorrect_rate(self):
        d=source("F3042")[0]
        d["rec_texts"]=["143.00" if x=="153.00" else x for x in d["rec_texts"]]
        self.assertEqual(invoke("F3042",d)[0],[])

    def test_floor_wrong_source_crop_rejected(self):
        a=dict(VERIFIED["F3042"],original_page_image_sha256="a"*64)
        self.assertEqual(invoke("F3042",manifest=a)[0],[])

    def test_parking_has_source_rate_but_no_qty_or_amount(self):
        rows,n=invoke("F2919")
        self.assertEqual(len(rows),1,n)
        x=rows[0]
        self.assertEqual((x["item_name"],x["unit"],x["quantity"],x["unit_price"],x["amount"]),
                         ("道闸闸杆","根",None,"2000",None))
        self.assertTrue(x["evidence"]["no_quantity_inference_allowed"])
        self.assertFalse(has_minimum_price_fields(x))

    def test_parking_damaged_price_rejected(self):
        d=source("F2919")[0]
        d["rec_texts"]=["200" if x=="2000" else x for x in d["rec_texts"]]
        self.assertEqual(invoke("F2919",d)[0],[])

    def test_signage_two_component_quotes_no_printed_composite_rate(self):
        rows,n=invoke("F1307")
        self.assertEqual(len(rows),2,n)
        self.assertEqual([x["quantity"] for x in rows],["27.36","1.00"])
        self.assertEqual([x["amount"] for x in rows],["8208.00","3400.00"])
        self.assertEqual([x["unit_price"] for x in rows],[None,None])
        self.assertEqual([x["arithmetic_status"] for x in rows],
                          ["NOT_EVALUATED","NOT_EVALUATED"])
        self.assertEqual(rows[0]["unit"],None)
        self.assertEqual(rows[1]["unit"],"个")

    def test_signage_no_invented_sum_when_material_corrupt(self):
        d=source("F1307")[0]
        d["rec_texts"]=["14" if x=="140.00" else x for x in d["rec_texts"]]
        self.assertEqual(invoke("F1307",d)[0],[])

    def test_signage_sibling_summary_not_duplicate_item(self):
        rows,_=invoke("F1307")
        self.assertNotIn("措施费",[r["item_name"] for r in rows])
        self.assertNotIn("税金",[r["item_name"] for r in rows])
        self.assertNotIn("小计",[r["item_name"] for r in rows])

    def test_all_five_sources_preserved_ocr(self):
        sources={sid:source(sid) for sid in PROVIDERS}
        digests={sid:hashlib.sha256(Path(z[3]).read_bytes()).hexdigest()
                 for sid,z in sources.items()}
        for sid in PROVIDERS:invoke(sid)
        self.assertEqual(digests,{sid:hashlib.sha256(Path(z[3]).read_bytes()).hexdigest()
                                  for sid,z in sources.items()})

if __name__=="__main__":unittest.main(verbosity=2)
