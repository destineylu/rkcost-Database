"""Real-source regression for full-corpus routing, OCR fallback, and isolated replay."""
import csv
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import run_pdf_corpus_full as full
from pdf_ocr_table import reconstruct

class FullCorpusIntegration(unittest.TestCase):
    def test_full_manifest_and_dedupe(self):
        docs=full.sources()
        self.assertEqual(len(docs),1349)
        self.assertEqual(sum(v["count"] for v in docs.values()),14265)
        self.assertEqual(sum(len(v["aliases"]) for v in docs.values()),1444)
        self.assertTrue(all(len(x["sha"])==64 for x in docs.values()))

    def test_safe_source_path(self):
        with self.assertRaises(ValueError):
            full.safe_source("../../../../windows/system.ini")

    def test_cached_ocr_real_detail_rows(self):
        p=full.OLD_OCR/"ocr-json"/"F0092-p0001.json"
        self.assertTrue(p.exists())
        rows,issues=reconstruct(json.loads(p.read_text(encoding="utf8")))
        self.assertGreaterEqual(len(rows),5)
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
        self.assertTrue(any(x["quantity"]=="-394.00" and x["unit_price"]=="105.00" for x in rows))

    def test_cached_contract_line_items(self):
        p=full.OLD_OCR/"ocr-json"/"F2012-p0003.json"
        rows,issues=reconstruct(json.loads(p.read_text(encoding="utf8")))
        self.assertGreaterEqual(len(rows),4)
        self.assertTrue(any(x["quantity"]=="100" and x["unit_price"]=="37.00"
                            and x["amount"]=="3700.00" for x in rows))

    def test_genuine_new_scan_invoice_and_nonprice_contract(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        self.assertTrue(db.is_file())
        conn=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            for sid in ("F3289","F1832"):
                row=conn.execute("select status,method,ocr_json from machine_page_checkpoint where source_id=?",(sid,)).fetchone()
                self.assertIsNotNone(row)
                self.assertTrue(row[1].startswith("OCR:"))
                self.assertTrue(Path(row[2]).is_file())
                records,problems=reconstruct(json.loads(Path(row[2]).read_text(encoding="utf8")))
                if sid=="F3289":
                    self.assertGreaterEqual(len(records),2)
                    self.assertTrue(any(x["quantity"]=="1" and x["unit_price"]=="3600"
                                        and x["amount"]=="3600" for x in records))
                    self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in records))
                else:
                    self.assertEqual(len(records),0)
                    self.assertIn("OCR_HEADER_NOT_IDENTIFIED",problems)
        finally:
            conn.close()

    def test_real_scanned_equipment_quote_composite_price(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_path=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3141' and page_number=1").fetchone()[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_path).read_text(encoding="utf8")))
        self.assertEqual(len(rows),3)
        self.assertEqual([(r["quantity"],r["unit_price"],r["amount"]) for r in rows],
                         [("1","15370","15370"),("1","57616","57616"),("1","27632","27632")])
        self.assertEqual(sum(int(r["amount"]) for r in rows),100618)
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" and
                            r["evidence"]["record_type"]=="COMPOSITE_PRICE" and
                            "OCR_COMPOSITE_UNIT_PRICE_CHECK_BASIS" in r["evidence"]["issues"]
                            for r in rows))

    def test_real_scanned_cost_component_header_and_nonprice(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_path=c.execute("select ocr_json from machine_page_checkpoint where source_id='F2040' and page_number=28").fetchone()[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_path).read_text(encoding="utf8")))
        self.assertGreaterEqual(len(rows),6)
        self.assertTrue(any(r["item_name"]=="给排水管道维修人工费" and
                            r["quantity"]=="1" and r["unit_price"]=="1200" for r in rows))
        self.assertTrue(all(not r["item_name"].startswith(("材料类别","人工类别","机械类别")) for r in rows))
        self.assertTrue(all(r["evidence"]["record_type"]=="COST_COMPONENT" for r in rows if r["unit"]=="元"))
        self.assertTrue(all(r["binding_status"]=="REVIEW_REQUIRED" for r in rows))

    def test_scanned_amount_only_quote_never_invents_unit_price(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_path=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3300'").fetchone()[0]
        finally:
            c.close()
        rows,problems=reconstruct(json.loads(Path(ocr_path).read_text(encoding="utf8")))
        self.assertEqual(len(rows),4)
        self.assertEqual([x["amount"] for x in rows],["16500","3500","11000","5000"])
        self.assertTrue(all(x["unit_price"] is None and x["evidence"]["record_type"]=="AMOUNT_ONLY"
                            and x["binding_status"]=="REVIEW_REQUIRED"
                            and x["arithmetic_status"]=="NOT_EVALUATED" for x in rows))

    def test_reprocess_preserves_previous_ocr_path(self):
        self.assertEqual(full.effective_mode("auto","OCR:FRESH_LOCAL_PPOCR_V5_SERVER",True),"ocr")
        self.assertEqual(full.effective_mode("auto","OCR:CURRENT_OCR_CACHE",True),"ocr")
        self.assertEqual(full.effective_mode("auto","NATIVE",True),"auto")
        self.assertEqual(full.effective_mode("auto","OCR:CURRENT_OCR_CACHE",False),"auto")
        self.assertEqual(full.effective_mode("native","OCR:CURRENT_OCR_CACHE",True),"native")

    def test_quote_first_priority_is_only_work_order(self):
        docs=full.sources().values()
        ordered=sorted(docs,key=full.quote_priority)
        self.assertEqual(len(ordered),1349)
        self.assertEqual(ordered[0]["sha"],min(ordered,key=full.quote_priority)["sha"])
        self.assertTrue(any("报价单" in Path(x["rel"]).stem for x in ordered[:30]))

    def test_split_vertical_unit_header_real_scanned_quote(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            q=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3549' and page_number=1").fetchone()
            self.assertIsNotNone(q)
            ocr_path=q[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_path).read_text(encoding="utf8")))
        self.assertEqual(len(rows),4)
        self.assertEqual([x["amount"] for x in rows],["16500","1900","1600","2100"])
        self.assertEqual(sum(int(x["amount"]) for x in rows),22100)
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_real_scanned_first_priced_row_not_swallowed_as_header(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            src=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3434' and page_number=1").fetchone()[0]
        finally:
            c.close()
        rows,notes=reconstruct(json.loads(Path(src).read_text(encoding="utf8")))
        self.assertEqual(len(rows),5)
        self.assertEqual((rows[0]["item_name"],rows[0]["quantity"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("铸铁排水管拆除","28","40","1120"))
        self.assertEqual(sum(int(x["amount"]) for x in rows),8960)
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))

    def test_page_structure_gate_rejects_partial_numeric_identifiers(self):
        self.assertFalse(full.has_minimum_price_fields(
            dict(item_name="1.2.1",unit=None,quantity="7",unit_price="100",
                 amount="1400",evidence={"context_known":False})))
        self.assertTrue(full.has_minimum_price_fields(
            dict(item_name="消防模块",unit="个",quantity="42",unit_price="110",
                 amount="4620",evidence={})))

    def test_scanned_drainage_quotation_notes_not_amount(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_file=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3208' and page_number=1").fetchone()[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_file).read_text(encoding="utf8")))
        self.assertEqual(len(rows),10)
        self.assertTrue(all(x["arithmetic_status"]=="PASS" and x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
        self.assertEqual(sum(float(x["amount"]) for x in rows),10097.0)
        self.assertEqual((rows[0]["item_name"],rows[0]["quantity"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("库房南北向排水沟剔凿","18.50","50.00","925.00"))

    def test_scanned_plate_heat_exchanger_split_quantity_and_unit(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_file=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3474' and page_number=1").fetchone()[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_file).read_text(encoding="utf8")))
        self.assertEqual(len(rows),15)
        self.assertEqual((rows[0]["item_name"],rows[0]["quantity"],rows[0]["unit"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("不损伤化学清洗","6","台","1600","9600"))
        self.assertTrue(any(x["arithmetic_status"]!="PASS" for x in rows))
        self.assertTrue(all(x["binding_status"]=="REVIEW_REQUIRED" for x in rows))
        headers=rows[0]["evidence"]["column_headers"]
        qty=next(x for x in headers if x["role"]=="quantity")
        self.assertEqual(len(qty["ocr_box_indices"]),2)

    def test_scanned_kitchen_quotation_first_item_beside_header(self):
        db=full.DATA/"full-corpus-machine-01"/"machine-drafts.sqlite3"
        c=sqlite3.connect(f"file:{db}?mode=ro",uri=True)
        try:
            ocr_file=c.execute("select ocr_json from machine_page_checkpoint where source_id='F3144' and page_number=1").fetchone()[0]
        finally:
            c.close()
        rows,issues=reconstruct(json.loads(Path(ocr_file).read_text(encoding="utf8")))
        self.assertGreaterEqual(len(rows),2)
        self.assertTrue(rows[0]["item_name"].startswith("排烟风机"))
        self.assertEqual((rows[0]["quantity"],rows[0]["unit"],rows[0]["unit_price"],rows[0]["amount"]),
                         ("1","台","355.00","355.00"))

    def test_annual_maintenance_frequency_not_vendor_price(self):
        import pymupdf
        from pdf_field_binding import records_for_table,cell_header_roles
        doc=next(x for x in full.sources().values() if x["id"]=="F2872")
        with pymupdf.open(full.safe_source(doc["rel"])) as pdf:
            rows=pdf[1].find_tables().tables[0].extract()
        schema=cell_header_roles(rows)
        self.assertEqual(schema["annual_frequency_col"],11)
        self.assertEqual(len(schema["groups"]),1)
        self.assertFalse(schema["comparison"])
        output,_=records_for_table(rows)
        self.assertEqual(len(output),20)
        self.assertEqual((output[0]["item_name"].replace(" ",""),output[0]["quantity"],
                          output[0]["unit_price"],output[0]["amount"]),
                         ("冷水机组阀门","3","47","282"))
        self.assertEqual(output[0]["evidence"]["item_code"],"2.1")
        self.assertEqual(output[0]["evidence"]["annual_frequency"],"2")
        self.assertTrue(all(x["arithmetic_status"]=="PASS_WITH_FREQUENCY"
                            and x["binding_status"]=="REVIEW_REQUIRED" for x in output))

    def test_atomic_idempotent_same_sha_page(self):
        doc=next(x for x in full.sources().values() if x["id"]=="F3032")
        with tempfile.TemporaryDirectory(prefix="pdf-full-test-",dir=full.DATA) as d:
            c=full.init_db(Path(d)/"drafts.sqlite3")
            evidence={"source_type":"NATIVE","method":"TEST","visual_verified":False}
            record={"row_index":1,"group_index":0,"item_name":"刷卡器",
                    "project_feature":None,"unit":"台","quantity":"6",
                    "unit_price":"830","amount":"4980","arithmetic_status":"PASS",
                    "binding_status":"PENDING_VISUAL","evidence":evidence}
            item={"status":"STRUCTURED","method":"TEST","native_text_chars":300,
                  "rows":[record],"review_reason":None}
            full.store_page(c,doc,1,item,1)
            full.store_page(c,doc,1,item,2)
            self.assertEqual(c.execute("select count(*) from machine_row_drafts").fetchone()[0],1)
            self.assertEqual(c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],1)
            self.assertEqual(c.execute("select attempts from machine_page_checkpoint").fetchone()[0],2)
            self.assertEqual(c.execute("pragma integrity_check").fetchone()[0],"ok")
            self.assertEqual(c.execute("pragma foreign_key_check").fetchall(),[])
            self.assertEqual(c.execute("select review_status from machine_row_drafts").fetchone()[0],"PENDING_VISUAL")
            c.close()

if __name__=="__main__":
    unittest.main(verbosity=2)
