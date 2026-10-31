"""Regression checks of isolated V11 quality evidence; no database writes."""
from __future__ import annotations
from pathlib import Path
from decimal import Decimal
from collections import Counter
from contextlib import closing
import csv,json,sqlite3,unittest
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/"data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017"
QA=BASE/"quality-precision-20261019"
def csvrows(name):
    with (QA/name).open("r",encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))
def jsondoc(name):
    return json.loads((QA/name).read_text("utf8"))

class TestV11IndependentQuality(unittest.TestCase):
    def test_original_900_numeric_boxes_and_strict_math(self):
        items=csvrows("V11-900-ORIGINAL-IMAGE-BOQ-ROW-EVIDENCE.csv")
        self.assertEqual(len(items),900)
        self.assertEqual(len({x["row_evidence_key"] for x in items}),900)
        self.assertEqual(len({(x["source_sha256"],x["source_pdf_page"]) for x in items}),235)
        for item in items:
            self.assertEqual(item["provenance_pdf_sha256_checked"],"TRUE")
            self.assertEqual(item["machine_ocr_image_sha256_verified"],"TRUE")
            self.assertEqual(item["all_three_numeric_image_cells_have_ink"],"TRUE")
            self.assertEqual(item["existing_machine_drafts"],"0")
            self.assertEqual(item["numeric_ocr_source_and_rendering_strong"],
                "TRUE" if (item["recognized_unit_trusted"]=="TRUE"
                           and item["full_length_item_code"]=="TRUE"
                           and float(item["minimum_ocr_numeric_recognition_confidence"])>=.9) else "FALSE")
            q,p,a=[Decimal(item[k].replace(",","")) for k in ("quantity","comprehensive_rate","amount")]
            self.assertLessEqual(abs(q*p-a),Decimal(".015"))
            self.assertEqual(item["original_page_independent_text_verification"],"False")
        self.assertEqual(sum(x["numeric_ocr_source_and_rendering_strong"]=="TRUE" for x in items),706)
        self.assertEqual(Counter(x["risk_classification"] for x in items),Counter({
          "NAME_OMITTED_OR_MULTILINE":385,"OCR_NUMERIC_AND_GEOMETRY_STRONG":321,
          "UNIT_TEXT_UNRELIABLE":69,"OCR_NUMERIC_CONFIDENCE_LT_90":5,
          "SHORT_OR_UNTRUSTED_ITEM_CODE":120}))

    def test_original_scan_frozen_cohorts(self):
        overall=jsondoc("V11-CONSOLIDATED-QUALITY-RECHECK-SUMMARY.json")
        self.assertEqual(overall["evaluated_price_named_zero_draft_pages"],1542)
        self.assertEqual(overall["P0_price_header_money_numeric_risk_pages"],362)
        self.assertEqual(overall["independent_std_BOQ_numeric_table_pages_with_candidates"],235)
        self.assertEqual(overall["unique_PDFs_with_new_zero_draft_Boq_proposals"],40)
        self.assertEqual(overall["visually_inspected_BOQ_rows_by_AI_only"],6)
        self.assertTrue(overall["V9_candidate_queue_intentionally_not_modified_this_round"])
        self.assertFalse(overall["full_original_page_row_recall_or_accuracy_not_yet_certified"] is False)

    def test_252_mismatch_formula_triage_and_18_priority(self):
        rows=csvrows("V11-252-AMOUNT-FACTOR-AND-ROUNDING-TRIAGE.csv")
        self.assertEqual(len(rows),252)
        self.assertEqual(len({x["draft_id"] for x in rows}),252)
        self.assertEqual(sum(x["V11_arithmetic_cause_triage"]=="P0_MISSING_ROW_BOUND_PRINTED_AMOUNT_EVIDENCE"
            for x in rows),18)
        self.assertEqual(len(csvrows("V11-P0-18-AMOUNT-SOURCE-UNBOUND.csv")),18)
        self.assertEqual(sum(x["V11_arithmetic_cause_triage"]=="P1_ROW_FACTOR_PRESENT_NEEDS_ORIENTATION"
            for x in rows),71)
        self.assertEqual(sum(x["V11_arithmetic_cause_triage"]=="P2_RATE_ROUNDING_COMPATIBLE"
            for x in rows),98)

    def test_source_image_AI_checks_are_not_engineer_approval(self):
        eight=jsondoc("V11-EIGHT-PRINTED-PRICE-SOURCE-IMAGE-AI-READBACK.json")
        six=jsondoc("V11-BOQ-SOURCE-IMAGE-AI-SIX-ROW-SPOTCHECK.json")
        self.assertEqual(eight["AI_visual_readback_corresponds_to_native_fields"],8)
        self.assertEqual(six["selected_AI_visual_sample_rows"],6)
        self.assertEqual(eight["manual_engineer_source_signoff_count"],0)
        self.assertEqual(six["human_accountant_or_engineer_approved_rows"],0)
        self.assertTrue(all(x["AI_source_image_numeric_readback_agrees"] for x in eight["items"]))
        self.assertTrue(all(x["explicitly_not_engineer_approved"] for x in six["samples"]))

    def test_production_machines_and_V9_untouched(self):
        with closing(sqlite3.connect("file:"+(BASE/"machine-drafts.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("pragma quick_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("select count(*) from machine_row_drafts").fetchone()[0],9976)
            self.assertEqual(db.execute("select count(*) from machine_page_checkpoint").fetchone()[0],14265)
            self.assertEqual(db.execute("select count(*) from machine_page_checkpoint where status='ERROR'").fetchone()[0],13)
        with closing(sqlite3.connect("file:"+(ROOT/"runtime/registry/v9-human-review/queue.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("select count(*) from items").fetchone()[0],791)
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0],0)
        with closing(sqlite3.connect("file:"+(ROOT/"runtime/registry/registry.sqlite3").resolve().as_posix()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("pragma quick_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("select count(*) from core_pricepublication").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
