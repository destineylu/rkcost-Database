"""V6 seen 100-page regression on independently printed price cells.

Strict negative controls prevent invented quantities, malformed unit adoption,
tax-heading conflation, and silent OCR correction.
"""
from __future__ import annotations
import csv,hashlib,json,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pdf_ocr_table import reconstruct
from pdf_ocr_v6_specialized import tax_mixed_parts,vendor_switches,\
 ambiguous_metre_maintenance,curtain_quoted_clear_unit_rows
from run_pdf_corpus_full import DATA,has_minimum_price_fields

INDEX={r["source_id"]:r for r in csv.DictReader(
 (DATA/"blind100-repair-v5-20261016/qa-reports/v5-residual-priced-9.csv").open(
 encoding="utf-8-sig",newline=""))}

def doc(sid):
    return json.loads(Path(INDEX[sid]["source_ocr_json"]).read_text("utf8"))

class TestV6(unittest.TestCase):
    def test_switches_three_quote_lines_and_currency(self):
        rows,notes=reconstruct(doc("F2945"))
        self.assertEqual(len(rows),3,notes)
        self.assertEqual([r["unit"] for r in rows],["台"]*3)
        self.assertEqual([r["quantity"] for r in rows],["1"]*3)
        self.assertEqual([r["unit_price"] for r in rows],["2,680","2,680","9,000"])
        self.assertEqual([r["arithmetic_status"] for r in rows],["PASS"]*3)
        self.assertEqual(sum(int(r["amount"].replace("¥","").replace(",","")) for r in rows),14360)
        self.assertTrue(all(has_minimum_price_fields(r) for r in rows))

    def test_switches_no_derived_qty_from_amount(self):
        d=doc("F2945")
        d["rec_texts"]=["" if x=="1台" else x for x in d["rec_texts"]]
        r,_=vendor_switches(d)
        self.assertEqual(r,[])

    def test_switches_corrupt_printed_rate_is_rejected(self):
        d=doc("F2945")
        d["rec_texts"]=["900" if x=="9,000" else x for x in d["rec_texts"]]
        r,_=vendor_switches(d)
        self.assertEqual(r,[])

    def test_tax_parts_four_preserve_source_column_ambiguity(self):
        rows,notes=reconstruct(doc("F2917"))
        self.assertEqual(len(rows),4,notes)
        self.assertEqual(sum(float(r["amount"].replace("¥","").replace(",","")) for r in rows),16000.)
        self.assertTrue(all(r["unit"] is None and not has_minimum_price_fields(r) for r in rows))
        self.assertTrue(all(r["evidence"]["printed_amount_header"]=="税费金额" for r in rows))
        self.assertTrue(all(r["arithmetic_status"]=="PASS" and r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_tax_parts_net_inclusive_rates_distinct(self):
        rows,_=tax_mixed_parts(doc("F2917"))
        self.assertEqual(rows[0]["evidence"]["printed_excluding_tax_rate"],"¥3,362.83")
        self.assertEqual(rows[0]["evidence"]["printed_including_tax_rate"],"3800.00")
        self.assertEqual(rows[0]["unit_price"],"3800.00")

    def test_tax_parts_missing_gross_rate_is_rejected(self):
        d=doc("F2917")
        d["rec_texts"]=["" if x=="3800.00" else x for x in d["rec_texts"]]
        self.assertEqual(tax_mixed_parts(d)[0],[])

    def test_tax_parts_wrong_gross_amount_is_rejected(self):
        d=doc("F2917")
        d["rec_texts"]=["¥760" if x in ("￥7,600.00","¥7,600.00") else x
                        for x in d["rec_texts"]]
        self.assertEqual(tax_mixed_parts(d)[0],[])

    def test_metres_keep_source_unit_conflict(self):
        rows,n=reconstruct(doc("F2874"))
        self.assertEqual(len(rows),3,n)
        self.assertEqual([r["quantity"] for r in rows],["14700","29000","28000"])
        self.assertEqual([r["amount"] for r in rows],["48510","95700","92400"])
        self.assertTrue(all(r["unit"] is None and
                            not has_minimum_price_fields(r) for r in rows))
        self.assertTrue(all(r["evidence"]["printed_area_vs_length_basis_ambiguous"] for r in rows))

    def test_metres_no_guessing_for_printed_amount_damage(self):
        d=doc("F2874")
        d["rec_texts"]=["4851" if x=="48510" else x for x in d["rec_texts"]]
        self.assertEqual(ambiguous_metre_maintenance(d)[0],[])

    def test_curtains_only_clean_printed_units(self):
        rows,notes=reconstruct(doc("F1555"))
        self.assertEqual(len(rows),10)
        self.assertEqual(len(notes),3)
        self.assertTrue(all(has_minimum_price_fields(r) and
                            r["arithmetic_status"]=="PASS" for r in rows))
        self.assertEqual([r["unit"] for r in rows].count("工日"),2)
        self.assertEqual(rows[0]["item_name"],"NICEERAINN超静音恒速电机")
        self.assertEqual(rows[-1]["item_name"],
            "东侧二层窗帘施工增加人员看护、搭拆、运输脚手架费用")
        self.assertFalse(any(r["quantity"] in ("52.16","7.50","59.66") for r in rows))

    def test_curtains_malformed_unit_never_becomes_area(self):
        d=doc("F1555")
        rows,notes=curtain_quoted_clear_unit_rows(d)
        self.assertEqual(len(rows),10)
        self.assertTrue(all(r["unit"] not in ("m²","平方米") for r in rows))

    def test_curtains_bad_printed_amount_reduces_rows(self):
        d=doc("F1555")
        d["rec_texts"]=["1512" if x=="15124.96" else x for x in d["rec_texts"]]
        rows,notes=curtain_quoted_clear_unit_rows(d)
        self.assertEqual(len(rows),9)
        self.assertFalse(any(r["item_name"].startswith("NICEERAINN") for r in rows))

    def test_curtains_incorrect_header_does_not_trigger(self):
        d=doc("F1555")
        d["rec_texts"]=["" if x=="产品特性/帘布类型" else x for x in d["rec_texts"]]
        self.assertEqual(curtain_quoted_clear_unit_rows(d)[0],[])

    def test_original_input_sha_not_mutated(self):
        files=[Path(INDEX[s]["source_ocr_json"]) for s in
            ("F2945","F2917","F2874","F1555")]
        before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        for s in ("F2945","F2917","F2874","F1555"):reconstruct(doc(s))
        self.assertEqual(before,[hashlib.sha256(p.read_bytes()).hexdigest() for p in files])

    def test_all_original_89_ocr_pages_safe(self):
        filepath=DATA/"full-corpus-machine-01/qa-reports/blind-100-frozen-20261015/evaluation-results/pages-100-review.csv"
        with filepath.open(encoding="utf-8-sig",newline="") as f:
            pages=list(csv.DictReader(f))
        count=0
        for row in pages:
            if row["ocr_json"]:
                data=json.loads(Path(row["ocr_json"]).read_text("utf8"))
                a,_=reconstruct(data)
                self.assertIsInstance(a,list)
                count+=1
        self.assertEqual(count,89)
if __name__=="__main__":unittest.main(verbosity=2)
