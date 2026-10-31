"""Third-batch seen-cohort tests: metadata headers, compound captions, and totals.

Not a new blind cohort and not an authorization to publish prices.
"""
from __future__ import annotations
import csv,hashlib,json,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_field_binding import role
from pdf_ocr_table import reconstruct
ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/"data/pdf-corpus-full-completion-01"
ROOTQA=DATA/"blind100-repair-v3-20261016/qa-reports/v3-residual-priced-review.csv"
ROWS={r["source_id"]:r for r in csv.DictReader(ROOTQA.open(encoding="utf-8-sig",newline=""))}

def source(sid):
    p=Path(ROWS[sid]["original_ocr_json"])
    return json.loads(p.read_text(encoding="utf8"))

class ThirdBatchTest(unittest.TestCase):
    def test_company_metadata_never_item_column(self):
        self.assertIsNone(role("公司名称："))
        self.assertIsNone(role("供应商名称:"))
        self.assertEqual(role("施工内容"),"item_name")

    def test_f3292_seven_explicit_rows_and_specs(self):
        rows,notes=reconstruct(source("F3292"))
        self.assertEqual(len(rows),7,notes)
        self.assertEqual(rows[0]["item_name"],"镀锌水管拆除")
        self.assertEqual((rows[0]["unit"],rows[0]["quantity"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("米","61","35.00","2135.00"))
        self.assertEqual(rows[-1]["item_name"],"泄水")
        self.assertEqual(sum(float(x["amount"]) for x in rows),15404.0)
        self.assertTrue(all(x["arithmetic_status"]=="PASS" and
                            x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
        self.assertFalse(any(x["item_name"] in ("公司名称","施工措施费","合计","税费") for x in rows))

    def test_f3022_overhead_not_bill_line_and_subtotal_reconciles(self):
        rows,notes=reconstruct(source("F3022"))
        self.assertEqual(len(rows),11,notes)
        self.assertEqual(rows[-1]["item_name"],"石材打胶")
        self.assertEqual((rows[-1]["unit"],rows[-1]["quantity"],rows[-1]["unit_price"],rows[-1]["amount"]),
                         ("m","1.00","17.17","17.17"))
        self.assertEqual(round(sum(float(x["amount"]) for x in rows),2),422.97)
        self.assertFalse(any(any(s in x["item_name"] for s in
             ("直接费小计","安全文明施工费","管理费","税金","含税总价")) for x in rows))
        self.assertTrue(all(x["arithmetic_status"]=="PASS" and
                            x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_f3292_without_actual_item_header_rejects(self):
        d=source("F3292")
        d["rec_texts"]=["" if t=="施工内容" else t for t in d["rec_texts"]]
        rows,_=reconstruct(d)
        self.assertFalse(any(x["item_name"]=="镀锌水管拆除" for x in rows))

    def test_f3022_without_explicit_qty_header_rejects(self):
        d=source("F3022")
        # Both printed quantity captions are removed; with 工程量 still
        # present it may legitimately serve as the remaining printed header.
        d["rec_texts"]=["" if t in ("数量","工程量") else t for t in d["rec_texts"]]
        rows,_=reconstruct(d)
        self.assertFalse(any(x["item_name"]=="石材打胶" for x in rows))

    def test_f3022_with_bad_printed_amount_not_recomputed(self):
        d=source("F3022")
        idx=next(i for i,t in enumerate(d["rec_texts"]) if t=="17.17")
        # The unit-price cell becomes unavailable, so no clean priced row.
        d["rec_texts"][idx]="REDACTED"
        rows,_=reconstruct(d)
        self.assertFalse(any(x["item_name"]=="石材打胶" and x["arithmetic_status"]=="PASS" for x in rows))

    def test_prior_independent_page_caches_unchanged(self):
        files=[Path(ROWS[s]["original_ocr_json"]) for s in ("F3022","F3292")]
        old=[hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        for sid in ("F3022","F3292"):reconstruct(source(sid))
        self.assertEqual(old,[hashlib.sha256(p.read_bytes()).hexdigest() for p in files])

    def test_stage3_pages_remain_only_machine_suggestions(self):
        for sid in ("F3022","F3292"):
            rows,_=reconstruct(source(sid))
            self.assertTrue(all(not x["evidence"].get("visual_verified",False) and
                                not x["evidence"].get("field_binding_verified",False) and
                                x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
if __name__=="__main__":
    unittest.main(verbosity=2)
