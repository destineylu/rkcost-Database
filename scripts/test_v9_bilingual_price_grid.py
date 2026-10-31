"""V9 recovery and money-audit strict regression tests, live DB read-only."""
from __future__ import annotations
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from run_pdf_corpus_full import DATA, ROOT, sources
from v9_bilingual_price_grid import parse, number, VERSION
from v9_stage_recovered_and_amounts import verified_maintenance_frequency_factor

LIVE=DATA/"machine-all-14265-bulk-20261017"

class V9Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ss=sources()
        cls.src=next(s for s in ss.values() if "F0077" in s["aliases"])

    @classmethod
    def payload(cls,page):
        stem=f"{cls.src['sha'][:20]}-p{page:05d}.json"
        path=LIVE/"ocr-json"/stem
        return json.loads(path.read_text(encoding="utf8"))

    def test_approved_original_p4_visual_14_recovered_exactly(self):
        rows,audit=parse(self.payload(4),source_id="F0077",
                         source_sha256=self.src["sha"],page_number=4)
        original=json.loads((LIVE/"quality-surveillance/source-image-evidence"/
            "F0077-page04-confirmed-missing-rows.json").read_text(encoding="utf8"))
        gold={r["printed_item_number"]:(number(r["quantity"]),number(r["unit_price"]),
                                       number(r["printed_amount"]))
              for r in original["source_visual_line_items"]}
        self.assertEqual(len(rows),14)
        self.assertEqual(set(gold),{r["printed_ordinal"] for r in rows})
        for row in rows:
            with self.subTest(item=row["printed_ordinal"]):
                self.assertEqual(tuple(number(row[k]) for k in
                    ("quantity","unit_price","amount")),gold[row["printed_ordinal"]])
                self.assertEqual(row["approval_status"],"AI_CANDIDATE_REVIEW_REQUIRED")
                evidence=row["source_evidence"]
                self.assertEqual(len(evidence["fields"]),5)
                self.assertEqual(len(set(evidence["header_indices"].values())),6)
        self.assertTrue(all(x["decision"]!="PROPOSE_ROW_UNAPPROVED"
                            for x in audit["ordinal_audit"]
                            if x["ordinal"] in ("2.0","2.9","3.0")))

    def test_f0077_p3_and_p6_strict_candidates(self):
        expected={3:9,4:14,6:11}
        for p,count in expected.items():
            with self.subTest(page=p):
                rows,audit=parse(self.payload(p))
                self.assertEqual(len(rows),count)
                self.assertEqual(audit["reason"],"HEADER_MATCHED_STRICT")
                self.assertEqual(len(rows),len({r["printed_ordinal"] for r in rows}))
                for row in rows:
                    q,unitprice,amount=(number(row[k]) for k in
                                        ("quantity","unit_price","amount"))
                    self.assertLessEqual(abs(q*unitprice-amount),
                                         number("0.01"))

    def test_uncertain_p7_p8_p9_fail_closed(self):
        for p in (7,8,9):
            if not (LIVE/"ocr-json"/f"{self.src['sha'][:20]}-p{p:05d}.json").is_file():
                continue
            with self.subTest(page=p):
                rows,audit=parse(self.payload(p))
                self.assertEqual(rows,[])
                self.assertIn(audit["reason"],
                    ("NONUNIQUE_PRINTED_ORDINALS","MISSING_OR_MULTIPLE_ENGLISH_HEADERS"))

    def test_incomplete_and_changed_amount_is_never_repaired(self):
        data=self.payload(4)
        mutated=dict(data)
        mutated["rec_texts"]=list(data["rec_texts"])
        index=mutated["rec_texts"].index("864.00")
        mutated["rec_texts"][index]="999.00"
        rows,stats=parse(mutated)
        self.assertEqual(len(rows),13)
        self.assertNotIn("2.1",{r["printed_ordinal"] for r in rows})
        self.assertEqual(stats["review_rows"],4)
        self.assertTrue(any(a["ordinal"]=="2.1" and
              a["decision"]=="REVIEW_ARITHMETIC_OR_NUMERIC_MISMATCH"
              for a in stats["ordinal_audit"]))

    def test_double_price_header_fails_closed(self):
        obj=self.payload(4)
        new=dict(obj)
        for name in ("rec_texts","rec_boxes","rec_scores"):
            new[name]=list(obj[name])
        i=new["rec_texts"].index("Unit Price")
        new["rec_texts"].append("Unit Price")
        new["rec_boxes"].append(list(new["rec_boxes"][i]))
        new["rec_scores"].append(new["rec_scores"][i])
        rows,stats=parse(new)
        self.assertEqual(rows,[])
        self.assertEqual(stats["reason"],"MISSING_OR_MULTIPLE_ENGLISH_HEADERS")

    def test_source_printed_frequency_multiplier_only_when_present(self):
        from contextlib import closing
        with closing(sqlite3.connect("file:"+(LIVE/"machine-drafts.sqlite3").resolve().as_posix()+
                                     "?mode=ro",uri=True,timeout=30)) as db:
            records=db.execute("""
                select source_id,quantity,unit_price,amount,evidence_json
                from machine_row_drafts
                where source_id='F3053' and arithmetic_status='MISMATCH'
            """).fetchall()
        self.assertEqual(len(records),16)
        self.assertTrue(all(verified_maintenance_frequency_factor(*r)
                            for r in records))
        sid,q,p,a,evidence=records[0]
        self.assertIsNone(verified_maintenance_frequency_factor("F9999",q,p,a,evidence))
        self.assertIsNone(verified_maintenance_frequency_factor(sid,q,p,"999999",evidence))
        modified=json.loads(evidence)
        modified["cells"][10]="8"
        self.assertIsNone(verified_maintenance_frequency_factor(
            sid,q,p,a,json.dumps(modified,ensure_ascii=False)))

    def test_ordinary_price_or_diagram_does_not_false_trigger(self):
        from run_pdf_corpus_full import sources
        ss=sources()
        for sid in ("F2009","F1609"):
            source=next(s for s in ss.values() if sid in s["aliases"])
            path=LIVE/"ocr-json"/f"{source['sha'][:20]}-p00001.json"
            if not path.is_file():
                continue
            with self.subTest(sid=sid):
                rows,_=parse(json.loads(path.read_text("utf8")))
                self.assertEqual(rows,[])

if __name__=="__main__":
    unittest.main(verbosity=2)
