"""V16 source-only regression invariants. NEVER publishes source prices."""
import unittest,sqlite3,csv,json,tempfile
from pathlib import Path
from contextlib import closing
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts import v16_corpus_acceptance as a

class V16SourceSafety(unittest.TestCase):
    def test_full_corpus_identity_and_frozen_source(self):
        with closing(a.ro(a.MACHINE)) as c:
            self.assertEqual(c.execute("select count(*) from source_documents").fetchone()[0],1349)
            self.assertEqual(c.execute("select count(*) from machine_page_checkpoint").fetchone()[0],14265)
            self.assertEqual(c.execute("select count(*) from machine_row_drafts").fetchone()[0],9976)
            self.assertEqual(c.execute("pragma integrity_check").fetchone()[0],"ok")
        with closing(a.ro(a.DATABASE)) as c:
            self.assertEqual(c.execute("select count(*) from sources").fetchone()[0],1349)
            self.assertEqual(c.execute("select count(*) from pages").fetchone()[0],14265)
            self.assertEqual(c.execute("select sum(page_count) from sources").fetchone()[0],14265)
            self.assertEqual(c.execute("select count(*) from sources where page_count=0").fetchone()[0],1)
            self.assertEqual(c.execute("select count(*) from pages where source_truth_status='SOURCE_TRUTH_VERIFIED'").fetchone()[0],0)
            self.assertEqual(c.execute("select sum(source_business_and_price_approved) from sources").fetchone()[0],0)
            self.assertEqual(c.execute("pragma quick_check").fetchone()[0],"ok")
    def test_aggregated_all_1349_document_source_dossier(self):
        p=a.OUT/"V16-1349-PDF-ACCEPTANCE-AND-UNRESOLVED-REGISTER.csv"
        self.assertTrue(p.exists())
        with p.open(encoding="utf-8-sig",newline="") as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),1349)
        self.assertEqual(len({x["sha"] for x in rows}),1349)
        self.assertEqual(sum(int(x["page_count"]) for x in rows),14265)
        source=[x for x in rows if x["source_id"]=="F1641"]
        self.assertEqual(len(source),1)
        self.assertEqual(int(source[0]["page_count"]),0)
    def test_v14_done_reused_but_not_source_certified(self):
        with closing(a.ro(a.DATABASE)) as c:
            self.assertEqual(c.execute("select count(*) from pages where independent_det_status='DONE_REUSED_V14'").fetchone()[0],1501)
            self.assertEqual(c.execute("select count(*) from pages where independent_rec_status='DONE_REUSED_V14'").fetchone()[0],1501)
            self.assertEqual(c.execute("select count(*) from pages where final_technical_status!='NOT_SOURCE_CERTIFIED'").fetchone()[0],0)
    def test_v16_second_ocr_original_crop_is_sha_bound(self):
        with closing(a.ro(a.DATABASE)) as c:
            r=c.execute("""SELECT p.independent_detection_evidence_file,
               p.source_sha,p.independent_raster_sha
               FROM pages p WHERE p.independent_det_status='DONE_V16'
               ORDER BY p.independent_checked_at LIMIT 1""").fetchone()
        self.assertIsNotNone(r)
        import gzip
        with gzip.open(r[0],"rt",encoding="utf8") as f:src=json.load(f)
        self.assertEqual(src["source_sha256"],r[1])
        self.assertEqual(src["rendered_raster_sha256"],r[2])
        self.assertTrue(src["source_price_line_completeness_NOT_verified"])
        self.assertTrue(src["unmatched_regions_are_NOT_price_row_truth"])
    def test_no_business_approval_or_price_publication(self):
        registry=a.ROOT/"runtime/registry/registry.sqlite3"
        v9=a.ROOT/"runtime/registry/v9-human-review/queue.sqlite3"
        with closing(a.ro(registry)) as c:
            self.assertEqual(c.execute("select count(*) from core_pricepublication").fetchone()[0],0)
        with closing(a.ro(v9)) as c:
            self.assertEqual(c.execute("select count(*) from items").fetchone()[0],1454)
            self.assertEqual(c.execute("select count(*) from events").fetchone()[0],0)
    def test_fourteen_thousand_page_source_task_is_idempotent_on_scratch(self):
        with tempfile.TemporaryDirectory(prefix="v16-safety-source-ledger-") as tmp:
            original_db,original_out=a.DATABASE,a.OUT
            try:
                # init() prints a status snapshot; isolate both the scratch
                # ledger and its output directory so regression tests cannot
                # write stale scratch state into the live acceptance folder.
                a.DATABASE=Path(tmp)/"machine_ledger.sqlite3"
                a.OUT=Path(tmp)/"out"
                a.OUT.mkdir(parents=True,exist_ok=True)
                a.init()
                with closing(a.ro(a.DATABASE)) as db:
                    ids_before=db.execute("select count(*) from pages").fetchone()[0]
                a.init()
                with closing(a.ro(a.DATABASE)) as db:
                    self.assertEqual(db.execute("select count(*) from pages").fetchone()[0],ids_before)
                    self.assertEqual(db.execute("select count(*) from sources").fetchone()[0],1349)
            finally:
                a.DATABASE,a.OUT=original_db,original_out

if __name__=="__main__":unittest.main(verbosity=2)
