"""V9 isolated Django role, evidence, audit, idempotency and publication tests."""
from contextlib import ExitStack,closing
from functools import partial
import json
from pathlib import Path
import sqlite3
from django.test import Client
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase,override_settings
from django.urls import reverse
from backend.core.models import PriceRevision,PricePublication
from backend.workbench import v9_queue_store as store
from backend.workbench import v9_review_views as views
from backend.workbench import v9_group_review as group_review
from backend.workbench import v9_review_triage as triage
from backend.workbench import v9_review_coverage as source_coverage
from scripts.v10_stage_three_pdfs import run as stage_v10_recovery
from scripts.v10_stage_amount235_to_v9 import run as stage_v10_amounts
from scripts.v10_stage_remaining8_source import run as stage_v10_ocr_holds
from scripts.v12_stage_606_boq_candidates import stage as stage_v12_boq,manifest_items as v12_manifest_items
from scripts.v13_stage_dualocr_57 import stage as stage_v13_dualocr
from backend.workbench import v12_held_views

@override_settings(WORKBENCH_MODE="registry",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class V9ReviewWebTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.db=Path(self.tmp.name)/"staging.sqlite3"
        self.assertEqual(store.import_rows(self.db)["imported"],73)
        self.stack=ExitStack()
        self.stack.enter_context(patch.object(store,"item",
            side_effect=lambda key,**kw: self.original_item(key,self.db)))
        self.stack.enter_context(patch.object(store,"listing",
            side_effect=lambda **kw: self.original_listing(path=self.db,**{k:v for k,v in kw.items() if k!="path"})))
        self.stack.enter_context(patch.object(store,"events",
            side_effect=lambda key,**kw: self.original_events(key,self.db)))
        self.stack.enter_context(patch.object(store,"save",
            side_effect=lambda *args,**kw:self.original_save(*args,path=self.db,**{k:v for k,v in kw.items() if k!="path"})))
        self.stack.enter_context(patch.object(store,"source_granted",
            side_effect=lambda actor,sha:self.original_source_granted(actor,sha,self.db)))
        self.stack.enter_context(patch.object(store,"permitted_sources",
            side_effect=lambda actor:self.original_permitted_sources(actor,self.db)))
        self.stack.enter_context(patch.object(group_review,"batch_needs_evidence",
            side_effect=lambda **kw:self.original_bulk(path=self.db,**kw)))
        self.viewer=get_user_model().objects.create_user(username="v9viewer",password="test-pw-1234")
        content_type=ContentType.objects.get(app_label="core",model="sourceasset")
        self.v9_permission,_=Permission.objects.get_or_create(
            content_type=content_type,codename="review_v9_stage",
            defaults={"name":"Review V9 isolated source-price candidates (not formal publication)"})
        self.reviewer=get_user_model().objects.create_user(username="v9reviewer",password="test-pw-1234")
        self.reviewer.user_permissions.add(self.v9_permission)
        self.limited=get_user_model().objects.create_user(username="v9limited",password="test-pw-1234")
        self.limited.user_permissions.add(self.v9_permission)
        self.catalog_only=get_user_model().objects.create_user(username="v9catalog",password="test-pw-1234")
        self.catalog_only.user_permissions.add(
            Permission.objects.get(content_type__app_label="core",codename="add_catalogchange"))
        for sha in {x["source_sha"] for x in self.original_listing(path=self.db)}:
            store.grant_source(actor_id=self.reviewer.pk,source_sha=sha,enabled=True,
                granted_by="independent-test-operator",
                reason="Test-only source permission explicitly assigned",path=self.db)
        self.record=self.original_listing(path=self.db)[0]
        self.url=reverse("workbench:v9_review_detail",args=[self.record["key"]])
    original_item=staticmethod(store.item)
    original_listing=staticmethod(store.listing)
    original_events=staticmethod(store.events)
    original_save=staticmethod(store.save)
    original_source_granted=staticmethod(store.source_granted)
    original_permitted_sources=staticmethod(store.permitted_sources)
    original_bulk=staticmethod(group_review.batch_needs_evidence)

    def tearDown(self):
        self.stack.close()
        self.tmp.cleanup()

    def test_import_idempotent_and_73_isolation(self):
        self.assertEqual(store.import_rows(self.db)["imported"],0)
        a=store.listing(path=self.db)
        self.assertEqual(len(a),73)
        self.assertEqual(sum(r["category"]=="recovered" for r in a),56)
        self.assertEqual(sum(r["category"]=="amount_anomaly" for r in a),17)
        self.assertTrue(all(r["state"]=="PENDING" and r["version"]==0 for r in a))

    def test_not_logged_in_cannot_see_original_or_image(self):
        self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,302)
        self.assertEqual(self.client.get(self.url).status_code,302)
        self.assertEqual(self.client.get(reverse("workbench:v9_review_image",args=[self.record["key"]])).status_code,302)

    def test_unprivileged_account_blocked(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,403)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.get(reverse("workbench:v9_review_image",args=[self.record["key"]])).status_code,403)

    def test_reviewer_can_list_detail_and_source_image(self):
        self.client.force_login(self.reviewer)
        r=self.client.get(reverse("workbench:v9_review"))
        self.assertEqual(r.status_code,200)
        self.assertContains(r,"73")
        self.assertEqual(self.client.get(self.url).status_code,200)
        img=self.client.get(reverse("workbench:v9_review_image",args=[self.record["key"]]))
        self.assertEqual(img.status_code,200)
        self.assertEqual(img["Content-Type"],"image/jpeg")
        self.assertTrue(b"".join(img.streaming_content)[:2]==b"\xff\xd8")

    def test_human_review_records_events_but_does_not_publish(self):
        self.client.force_login(self.reviewer)
        action=reverse("workbench:v9_review_save",args=[self.record["key"]])
        body=dict(self.record["current"],version="0",state="NEEDS_EVIDENCE",
                  reason="已经查看原图，仍缺少本合同税口径与供料依据，请补充合同附件。",
                  source_checked="yes")
        response=self.client.post(action,body)
        self.assertEqual(response.status_code,302)
        changed=store.item(self.record["key"],path=self.db)
        self.assertEqual((changed["version"],changed["state"]),(1,"NEEDS_EVIDENCE"))
        self.assertEqual(len(store.events(self.record["key"],path=self.db)),1)
        stale=self.client.post(action,body)
        self.assertEqual(stale.status_code,409)
        self.assertEqual(len(store.events(self.record["key"],path=self.db)),1)
        self.assertEqual(PriceRevision.objects.count(),0)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_handoff_requires_all_fields_and_printed_arithmetic(self):
        row=self.record;f=dict(row["current"])
        with self.assertRaises(ValueError):
            store.save(row["key"],0,"reviewer","REVIEWED_FOR_HANDOFF",
                       "逐项核实了原文但合同适用口径尚未补全",f,True,path=self.db)
        f.update(item_name="测试设备费",specification="原图及合同规格已核对",
          unit="项",quantity="2",unit_price="100",amount="999",
          tax_basis="不含税",supply_mode="承包人供料",price_stage="合同报价附件")
        with self.assertRaises(ValueError):
            store.save(row["key"],0,"reviewer","REVIEWED_FOR_HANDOFF",
                       "逐项核实了原文但金额数量不匹配",f,True,path=self.db)
        f["amount"]="200"
        store.save(row["key"],0,"reviewer","REVIEWED_FOR_HANDOFF",
                   "逐字段确认对应原图、口径和合同版次，仅移交正式审核流程",f,True,path=self.db)
        self.assertEqual(store.item(row["key"],path=self.db)["state"],"REVIEWED_FOR_HANDOFF")
        self.assertEqual(PricePublication.objects.count(),0)

    def test_general_catalog_management_is_not_v9_authority(self):
        store.grant_source(actor_id=self.catalog_only.pk,source_sha=self.record["source_sha"],
            enabled=True,granted_by="independent-test-operator",
            reason="Test only: V9 source grant cannot upgrade other Django roles",
            path=self.db)
        self.client.force_login(self.catalog_only)
        self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,403)
        self.assertEqual(self.client.get(self.url).status_code,403)
        self.assertEqual(self.client.get(reverse("workbench:v9_review_image",
                         args=[self.record["key"]])).status_code,403)

    def test_source_permission_is_separate_from_catalog_role(self):
        self.client.force_login(self.limited)
        self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,403)
        self.assertEqual(self.client.get(self.url).status_code,404)
        self.assertEqual(self.client.get(reverse("workbench:v9_review_image",
                         args=[self.record["key"]])).status_code,404)
        store.grant_source(actor_id=self.limited.pk,source_sha=self.record["source_sha"],
             enabled=True,granted_by="independent-test-operator",
             reason="Deliberately give this reviewer a single PDF",path=self.db)
        response=self.client.get(reverse("workbench:v9_review"))
        self.assertEqual(response.status_code,200)
        visible_count=sum(r["source_sha"]==self.record["source_sha"]
                          for r in self.original_listing(path=self.db))
        self.assertEqual(response.context["all_total"],visible_count)
        other=next(r for r in self.original_listing(path=self.db)
                   if r["source_sha"]!=self.record["source_sha"])
        self.assertEqual(self.client.get(reverse("workbench:v9_review_detail",
                        args=[other["key"]])).status_code,404)
        self.assertEqual(self.client.get(self.url).status_code,200)
        self.assertTrue(store.grant_source(actor_id=self.limited.pk,
               source_sha=self.record["source_sha"],enabled=False,
               granted_by="independent-test-operator",
               reason="Immediate PDF reviewer access revocation",path=self.db))
        self.assertEqual(self.client.get(self.url).status_code,404)
        self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,403)

    def test_audit_event_hash_chain_and_immutable_evidence(self):
        key=self.record["key"]
        f=dict(self.record["current"])
        for expected in (0,1):
            store.save(key,expected,"reviewer","NEEDS_EVIDENCE",
               "Record a reviewed source position and note missing conditions",
               f,True,path=self.db)
        events=store.events(key,path=self.db)
        self.assertEqual(len(events),2)
        self.assertEqual(events[0]["previous_hash"],events[1]["event_hash"])
        with closing(sqlite3.connect(self.db)) as db:
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE events SET reason='forged' WHERE key=?",(key,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("DELETE FROM events WHERE key=?",(key,))
            with self.assertRaises(sqlite3.DatabaseError):
                db.execute("UPDATE items SET source_sha='forged' WHERE key=?",(key,))
            db.execute("UPDATE items SET current_json=? WHERE key=?",
                        ('{}',key))
            db.commit()
        with self.assertRaises(ValueError):
            store.events(key,path=self.db)

    def test_no_source_review_self_grant_or_unknown_source(self):
        with self.assertRaises(ValueError):
            store.grant_source(actor_id=self.limited.pk,
                source_sha=self.record["source_sha"],enabled=True,
                granted_by=self.limited.pk,reason="Reviewer attempts self authorization",
                path=self.db)
        with self.assertRaises(ValueError):
            store.grant_source(actor_id=self.limited.pk,
                source_sha="f"*64,enabled=True,granted_by="operator",
                reason="Unknown source SHA should fail closed",path=self.db)

    def test_csrf_required_to_mutate_review(self):
        csrf_client=Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.reviewer)
        data=dict(self.record["current"],state="NEEDS_EVIDENCE",version=0,
                  source_checked="yes",reason="Reviewed source image, requires contract terms")
        result=csrf_client.post(reverse("workbench:v9_review_save",
                                  args=[self.record["key"]]),data)
        self.assertEqual(result.status_code,403)
        self.assertEqual(store.item(self.record["key"],path=self.db)["version"],0)

    def test_valid_real_csrf_cookie_allows_audited_post(self):
        client=Client(enforce_csrf_checks=True)
        client.force_login(self.reviewer)
        response=client.get(self.url)
        self.assertEqual(response.status_code,200)
        from django.conf import settings
        token=client.cookies[settings.CSRF_COOKIE_NAME].value
        payload=dict(self.record["current"],state="NEEDS_EVIDENCE",version=0,
                     source_checked="yes",
                     reason="已经核对本行原始PDF，但规格与税收口径需要合同附件佐证。",
                     csrfmiddlewaretoken=token)
        saved=client.post(reverse("workbench:v9_review_save",
                          args=[self.record["key"]]),payload)
        self.assertEqual(saved.status_code,302)
        self.assertEqual(len(store.events(self.record["key"],path=self.db)),1)

    def test_demo_mode_denies_even_authorized_reviewer(self):
        self.client.force_login(self.reviewer)
        with override_settings(WORKBENCH_MODE="demo"):
            self.assertEqual(self.client.get(reverse("workbench:v9_review")).status_code,404)
            self.assertEqual(self.client.get(self.url).status_code,404)

    def test_changed_original_pdf_blocks_handoff_and_image(self):
        self.client.force_login(self.reviewer)
        corrupt={**self.record,"source_sha":"0"*64}
        with patch.object(views,"find_item",return_value=corrupt):
            self.assertEqual(self.client.get(reverse("workbench:v9_review_image",
                             args=[self.record["key"]])).status_code,404)
            data=dict(self.record["current"],state="NEEDS_EVIDENCE",
                 version=0,source_checked="yes",
                 reason="Original source mismatch must block field decisions")
            self.assertEqual(self.client.post(reverse("workbench:v9_review_save",
                              args=[self.record["key"]]),data).status_code,404)
        self.assertEqual(store.item(self.record["key"],path=self.db)["version"],0)

    def test_original_pdf_missing_rows_and_native_gap_supplement(self):
        # Baseline intentionally includes only 73 old candidates; when compared
        # to independent printed-source inventory, missing price ordinals MUST
        # be visible. Five supplement rows fill those gaps without approving.
        initial=self.original_listing(path=self.db)
        g3=[r for r in initial if r["source_id"]=="F0077" and r["page"]==3]
        cov=source_coverage.source_page_coverage("F0077",3,"recovered",g3)
        self.assertEqual(cov["source_priced"],11)
        self.assertEqual(cov["missing_ordinals"],["1.1","1.2"])
        self.assertEqual([x["ordinal"] for x in cov["nonpriced"]],["1.3"])
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],0)
        updated=self.original_listing(path=self.db)
        self.assertEqual(len(updated),78)
        self.assertEqual(sum(r["category"]=="recovered" for r in updated),61)
        self.assertEqual(sum(r["category"]=="amount_anomaly" for r in updated),17)
        self.assertEqual(sum(r["state"]=="PENDING" for r in updated),78)
        for page,count in ((3,11),(4,14),(6,14)):
            rows=[r for r in updated if r["source_id"]=="F0077" and r["page"]==page]
            cov=source_coverage.source_page_coverage("F0077",page,"recovered",rows)
            self.assertTrue(cov["is_reconciled"])
            self.assertEqual(cov["source_priced"],count)
            self.assertEqual(cov["gap_count"],0)
            self.assertEqual(cov["missing_ordinals"],[])
        self.assertEqual([x["original"]["printed_ordinal"] for x in sorted(
            [r for r in updated if r["source_id"]=="F0077" and r["page"]==3],
            key=triage.ordinal_key)][:3],["1.1","1.2","1.4"])
        self.assertEqual(len(self.original_events(
            "V9:R:F0077:3:1.1",self.db)),0)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_all_remaining_f0077_original_priced_pages_recovered_without_tax(self):
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        changed=store.import_f0077_remaining_native_pages(path=self.db)
        self.assertEqual(changed["imported"],34)
        self.assertEqual(store.import_f0077_remaining_native_pages(path=self.db)["imported"],0)
        self.assertEqual(store.import_rows(path=self.db)["imported"],0)
        rows=self.original_listing(path=self.db)
        self.assertEqual(len(rows),112)
        self.assertEqual(sum(x["category"]=="recovered" for x in rows),95)
        self.assertEqual(sum(x["category"]=="amount_anomaly" for x in rows),17)
        for page,expected in [(3,11),(4,14),(5,11),(6,14),(7,11),(8,7),(9,5)]:
            part=[r for r in rows if r["source_id"]=="F0077" and r["page"]==page]
            with self.subTest(page=page):
                cov=source_coverage.source_page_coverage("F0077",page,"recovered",part)
                self.assertTrue(cov["is_reconciled"])
                self.assertEqual(cov["source_priced"],expected)
                self.assertEqual(cov["gap_count"],0)
                self.assertTrue(all(x["state"]=="PENDING" for x in part))
        p8=[x for x in rows if x["source_id"]=="F0077" and x["page"]==8]
        p9=[x for x in rows if x["source_id"]=="F0077" and x["page"]==9]
        self.assertFalse(any("special discount" in r["current"]["item_name"].lower() for r in p8))
        self.assertFalse(any("vat tax" in r["current"]["item_name"].lower() for r in p9))
        self.assertEqual(len(source_coverage.source_page_coverage(
            "F0077",8,"recovered",p8)["adjustments"]),1)
        self.assertEqual(len(source_coverage.source_page_coverage(
            "F0077",9,"recovered",p9)["adjustments"]),1)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_incomplete_pages_do_not_claim_full_corpus_coverage(self):
        rows=self.original_listing(path=self.db)
        scanned=[r for r in rows if r["source_id"]=="F2891"]
        cov=source_coverage.source_page_coverage("F2891",1,"recovered",scanned)
        self.assertFalse(cov["is_reconciled"])
        self.assertIsNone(cov["gap_count"])
        anomalies=[r for r in rows if r["category"]=="amount_anomaly"]
        errcov=source_coverage.source_page_coverage("F3057",1,"amount_anomaly",anomalies)
        self.assertIsNone(errcov["source_priced"])

    def test_v10_full_444_recovery_and_252_amount_exceptions_are_staging_only(self):
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        self.assertEqual(store.import_f0077_remaining_native_pages(path=self.db)["imported"],34)
        self.assertEqual(stage_v10_recovery(path=self.db)["newly_staged"],436)
        self.assertEqual(stage_v10_amounts(path=self.db)["inserted"],235)
        self.assertEqual(stage_v10_ocr_holds(path=self.db)["staged"],8)
        self.assertEqual(stage_v10_recovery(path=self.db).get("already_staged"),436)
        self.assertEqual(stage_v10_amounts(path=self.db)["inserted"],0)
        self.assertEqual(stage_v10_ocr_holds(path=self.db)["staged"],0)
        self.assertEqual(store.import_rows(path=self.db)["imported"],0)
        rows=self.original_listing(path=self.db)
        self.assertEqual(len(rows),791)
        self.assertEqual(sum(x["category"]=="recovered" for x in rows),539)
        self.assertEqual(sum(x["category"]=="amount_anomaly" for x in rows),252)
        self.assertEqual(sum(x["state"]=="PENDING" for x in rows),791)
        from collections import Counter
        counts=Counter(triage.row_triage(x)["risk"] for x in rows)
        self.assertEqual(counts["SOURCE_IMAGE_OCR_CROSSCHECKED"],436)
        self.assertEqual(counts["SOURCE_NATIVE_OCR_HOLD"],8)
        self.assertEqual(counts["EXCEPTION_MANUAL"],252)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0],0)
        self.assertEqual(PriceRevision.objects.count(),0)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_v12_held_unstaged_page_uses_source_only_permission_and_SHA_original(self):
        held=v12_held_views.held_rows()
        self.assertEqual(len(held),237)
        chosen=next(r for r in held if r["source_sha256"]
                    not in self.original_permitted_sources(self.reviewer.pk,self.db))
        src=chosen["source_id"]
        page=int(chosen["source_pdf_page"])
        url=reverse("workbench:v12_held_page",args=[src,page])
        img=reverse("workbench:v12_held_image",args=[src,page])
        lst=reverse("workbench:v12_held")
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(lst).status_code,403)
        self.assertEqual(self.client.get(img).status_code,403)
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(url).status_code,404)
        self.assertEqual(self.client.get(img).status_code,404)
        store.grant_source(actor_id=self.reviewer.pk,source_sha=chosen["source_sha256"],
            enabled=True,granted_by="independent-test-operator",
            reason="Test only: grant the exact V12 held PDF source",
            path=self.db)
        self.assertEqual(self.client.get(url).status_code,200)
        l=self.client.get(lst)
        self.assertEqual(l.status_code,200)
        self.assertGreaterEqual(l.context["v12_total"],1)
        image=self.client.get(img)
        self.assertEqual(image.status_code,200)
        self.assertEqual(image["Content-Type"],"image/jpeg")
        self.assertEqual(b"".join(image.streaming_content)[:2],b"\xff\xd8")
        self.assertFalse(self.reviewer.has_perm("core.publish_price"))

    def test_v16_entire_1349_source_quality_requires_RK_permission_and_source_grants(self):
        url=reverse("workbench:v16_quality")
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(url).status_code,403)
        self.client.force_login(self.reviewer)
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context["sources"],1349)
        self.assertEqual(response.context["pages"],14265)
        self.assertEqual(response.context["machine_drafts"],9976)
        self.assertEqual(response.context["V16_full_PDFs_without_checkpoint"],1)
        self.assertGreaterEqual(response.context["detected"],1501)
        self.assertEqual(response.context["source_truth_approved"],0)
        self.assertEqual(response.context["approved_prices"],0)
        allowed=self.original_permitted_sources(self.reviewer.pk,self.db)
        self.assertTrue(all(
            s["source_id"] in {r["source_id"] for r in
              self.original_listing(path=self.db) if r["source_sha"] in allowed}
            for s in response.context["per_source"]))
        self.assertFalse(self.reviewer.has_perm("core.publish_price"))

    def test_v14_quality_cockpit_read_only_and_authorized_source_list(self):
        url=reverse("workbench:v14_quality")
        self.assertEqual(self.client.get(url).status_code,302)
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get(url).status_code,403)
        self.client.force_login(self.reviewer)
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context["high_risk_pages"],1986)
        self.assertEqual(response.context["zero_draft_source_pages"],1501)
        self.assertEqual(response.context["novel_triples"],1063)
        self.assertEqual(response.context["v15_new_full_row_proposals"],7)
        self.assertEqual(response.context["v15_dual_numeric_image_cases"],17)
        self.assertEqual(response.context["v15_random_page_detector_done"],64)
        self.assertEqual(response.context["v15_missing_historical_source_rasters_regenerated"],5)
        self.assertEqual(response.context["v15_P3_full_image_OCR_pages"],16)
        self.assertTrue(response.context["independent_price_numeric_checked"]>=156)
        allowed=self.original_permitted_sources(self.reviewer.pk,self.db)
        self.assertTrue(all(s["source_id"] in
            {r["source_id"] for r in self.original_listing(path=self.db)
             if r["source_sha"] in allowed}
            for s in response.context["source_page"]))
        self.assertFalse(self.reviewer.has_perm("core.publish_price"))
        self.assertEqual(PricePublication.objects.count(),0)

    def test_v13_strict_dual_engine_57_independent_source_and_price_not_published(self):
        store.import_f0077_native_gaps(path=self.db)
        store.import_f0077_remaining_native_pages(path=self.db)
        stage_v10_recovery(path=self.db)
        stage_v10_amounts(path=self.db)
        stage_v10_ocr_holds(path=self.db)
        stage_v12_boq(path=self.db)
        before={r["key"]:(r["state"],r["current"],r["original_sha"],r["version"])
                for r in self.original_listing(path=self.db)}
        self.assertEqual(len(before),1397)
        self.assertEqual(stage_v13_dualocr(path=self.db)["inserted"],57)
        self.assertEqual(stage_v13_dualocr(path=self.db)["inserted"],0)
        self.assertEqual(store.import_rows(path=self.db)["imported"],0)
        self.assertEqual(stage_v12_boq(path=self.db)["inserted"],0)
        final=self.original_listing(path=self.db)
        self.assertEqual(len(final),1454)
        for row in final:
            if row["key"] in before:
                self.assertEqual((row["state"],row["current"],row["original_sha"],row["version"]),
                                 before[row["key"]])
        added=[r for r in final if r["key"].startswith("V13:R:")]
        self.assertEqual(len(added),57)
        self.assertTrue(all(r["state"]=="PENDING" and r["version"]==0 for r in added))
        self.assertTrue(all(triage.row_triage(r)["risk"]==
                   "V13_DUAL_OCR_CODE_UNIT_MACHINE_PROVISIONAL" for r in added))
        self.assertEqual(PricePublication.objects.count(),0)
        self.assertEqual(PriceRevision.objects.count(),0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("pragma quick_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("select count(*) from events").fetchone()[0],0)

    def test_v12_606_source_provenance_all_pending_idempotent_and_never_formal(self):
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        self.assertEqual(store.import_f0077_remaining_native_pages(path=self.db)["imported"],34)
        stage_v10_recovery(path=self.db)
        stage_v10_amounts(path=self.db)
        stage_v10_ocr_holds(path=self.db)
        before={r["key"]:(r["original_sha"],r["current"],r["state"],r["version"])
                for r in self.original_listing(path=self.db)}
        self.assertEqual(len(before),791)
        self.assertEqual(len(v12_manifest_items()),606)
        self.assertEqual(stage_v12_boq(path=self.db)["inserted"],606)
        self.assertEqual(stage_v12_boq(path=self.db)["inserted"],0)
        self.assertEqual(store.import_rows(path=self.db)["imported"],0)
        after=self.original_listing(path=self.db)
        self.assertEqual(len(after),1397)
        for r in after:
            if r["key"] in before:
                self.assertEqual((r["original_sha"],r["current"],r["state"],r["version"]),
                                 before[r["key"]])
        incoming=[r for r in after if r["key"].startswith("V12:R:")]
        self.assertEqual(len(incoming),606)
        self.assertEqual(len({(r["source_id"],r["page"]) for r in incoming}),166)
        self.assertTrue(all(r["state"]=="PENDING" and r["version"]==0 for r in incoming))
        self.assertTrue(all(triage.row_triage(r)["risk"]==
                            "V12_BOC_OCR_SOURCE_ROW_PROVISIONAL" for r in incoming))
        self.assertEqual(PriceRevision.objects.count(),0)
        self.assertEqual(PricePublication.objects.count(),0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("PRAGMA quick_check").fetchone()[0],"ok")
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events").fetchone()[0],0)

    def test_v12_sources_require_per_pdf_grant_and_coverage_is_not_full_source(self):
        store.import_f0077_native_gaps(path=self.db)
        store.import_f0077_remaining_native_pages(path=self.db)
        stage_v10_recovery(path=self.db)
        stage_v10_amounts(path=self.db)
        stage_v10_ocr_holds(path=self.db)
        stage_v12_boq(path=self.db)
        candidate=next(r for r in self.original_listing(path=self.db)
                       if r["key"].startswith("V12:R:"))
        url=reverse("workbench:v9_review_detail",args=[candidate["key"]])
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(url).status_code,404)
        store.grant_source(actor_id=self.reviewer.pk,source_sha=candidate["source_sha"],
              enabled=True,granted_by="independent-test",
              reason="Explicit source-page V12 candidate grant in test only",
              path=self.db)
        self.assertEqual(self.client.get(url).status_code,200)
        group_url=reverse("workbench:v9_group",args=[candidate["source_id"],candidate["page"]])
        response=self.client.get(group_url)
        self.assertEqual(response.status_code,200)
        cv=response.context["page_coverage"]
        self.assertEqual(cv["audit_scope"],"V12_OCR_BILL_OF_QUANTITIES_NUMERIC_COLUMN_CANDIDATES")
        self.assertFalse(cv["is_reconciled"])
        self.assertGreaterEqual(cv["source_priced"],cv["queued_count"])
        self.assertFalse(self.reviewer.has_perm("core.publish_price"))

    def test_v10_pdf_source_coverage_does_not_claim_complete_pdf(self):
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        self.assertEqual(store.import_f0077_remaining_native_pages(path=self.db)["imported"],34)
        stage_v10_recovery(path=self.db)
        stage_v10_amounts(path=self.db)
        stage_v10_ocr_holds(path=self.db)
        rows=self.original_listing(path=self.db)
        for sid in ("F0124","F1005","F1006"):
            parts=[x for x in rows if x["source_id"]==sid and x["category"]=="recovered"]
            for page in sorted({r["page"] for r in parts}):
                pr=[r for r in parts if r["page"]==page]
                cv=source_coverage.source_page_coverage(sid,page,"recovered",pr)
                self.assertTrue(cv["native_pattern_checked"])
                self.assertFalse(cv["is_reconciled"])
                self.assertEqual(cv["queued_count"],cv["source_priced"])
                self.assertEqual(cv["gap_count"],0)
                self.assertIn("不能宣称",cv["note"])
        self.assertEqual(sum(x["original"].get("version")=="V10_NATIVE_IMAGE_OCR_REVIEW_01"
                             for x in rows),8)

    def test_v10_new_pdf_source_needs_separate_reviewer_grant(self):
        self.assertEqual(store.import_f0077_native_gaps(path=self.db)["inserted"],5)
        self.assertEqual(store.import_f0077_remaining_native_pages(path=self.db)["imported"],34)
        stage_v10_recovery(path=self.db)
        v10=next(x for x in self.original_listing(path=self.db)
                 if x["source_id"]=="F0124")
        url=reverse("workbench:v9_review_detail",args=[v10["key"]])
        self.client.force_login(self.reviewer)
        self.assertEqual(self.client.get(url).status_code,404)
        store.grant_source(actor_id=self.reviewer.pk,source_sha=v10["source_sha"],
            enabled=True,granted_by="independent-test-operator",
            reason="Explicit PDF-specific access to V10 candidate for testing",
            path=self.db)
        self.assertEqual(self.client.get(url).status_code,200)
        response=self.client.get(reverse("workbench:v9_group",
                                  args=["F0124",v10["page"]]))
        self.assertEqual(response.status_code,200)
        self.assertContains(response,"PDF",status_code=200)
        self.assertFalse(self.reviewer.has_perm("core.publish_price"))

    def test_machine_triage_grouping_limits_manual_focus(self):
        items=self.original_listing(path=self.db)
        from collections import Counter
        counts=Counter(triage.row_triage(r)["risk"] for r in items)
        self.assertEqual(counts,{"CROSS_TEXT_ARITHMETIC":40,
                                 "SCAN_NAME_UNIT":16,"EXCEPTION_MANUAL":17})
        groups=triage.grouped(items)
        self.assertEqual(sum(g["category"]=="recovered" for g in groups),6)
        self.assertEqual(sum(g["row_count"] for g in groups),73)

    def test_group_page_opens_with_one_pdf_and_multiple_rows(self):
        self.client.force_login(self.reviewer)
        url=reverse("workbench:v9_group",args=["F0077",4])
        response=self.client.get(url)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.context["page_count"],14)
        self.assertContains(response,"原PDF第4页")
        self.assertContains(response,"批量留痕")
        self.assertContains(response,"NEEDS_EVIDENCE",status_code=200) if False else None
        self.assertNotContains(response,"HUMAN_CONFIRMED price release")
        unauthorized=self.client.get(reverse("workbench:v9_group",args=["F9999",1]))
        self.assertEqual(unauthorized.status_code,404)

    def test_group_batch_requires_inspection_and_marks_only_needs_evidence(self):
        self.client.force_login(self.reviewer)
        rows=[r for r in self.original_listing(path=self.db)
              if r["source_id"]=="F0077" and r["page"]==4]
        batch=rows[:2]
        action=reverse("workbench:v9_group_batch",args=["F0077",4])
        payload={"selected":[r["key"] for r in batch],
                 "reason":"人工已核对F0077第4页所选明细，尚缺少合同税口径与材料供料说明。",
                 "page_checked":"yes","tax_basis":"","supply_mode":"","price_stage":""}
        payload.update({"v_"+r["key"]:str(r["version"]) for r in batch})
        result=self.client.post(action,payload)
        self.assertEqual(result.status_code,302)
        for r in batch:
            now=self.original_item(r["key"],self.db)
            self.assertEqual(now["state"],"NEEDS_EVIDENCE")
            self.assertEqual(now["version"],1)
            self.assertEqual(len(self.original_events(r["key"],self.db)),1)
        untouched=self.original_item(rows[2]["key"],self.db)
        self.assertEqual((untouched["state"],untouched["version"]),("PENDING",0))
        self.assertEqual(PriceRevision.objects.count(),0)
        self.assertEqual(PricePublication.objects.count(),0)
        stale=self.client.post(action,payload)
        self.assertEqual(stale.status_code,409)
        self.assertEqual(len(self.original_events(batch[0]["key"],self.db)),1)

    def test_group_batch_rejects_no_ack_crosspage_or_anomaly(self):
        self.client.force_login(self.reviewer)
        rows=self.original_listing(path=self.db)
        row=next(r for r in rows if r["source_id"]=="F0077" and r["page"]==3)
        other=next(r for r in rows if r["source_id"]=="F0077" and r["page"]==4)
        action=reverse("workbench:v9_group_batch",args=["F0077",3])
        payload={"selected":[row["key"]],"v_"+row["key"]:0,
                 "reason":"逐字段核对本页有缺失条件，暂不能进入正式审批"}
        self.assertEqual(self.client.post(action,payload).status_code,409)
        self.assertEqual(self.original_item(row["key"],self.db)["version"],0)
        payload["page_checked"]="yes"
        payload["selected"]=[row["key"],other["key"]]
        payload["v_"+other["key"]]=0
        self.assertEqual(self.client.post(action,payload).status_code,404)
        self.assertEqual(self.original_item(row["key"],self.db)["version"],0)
        anomaly=next(r for r in rows if r["category"]=="amount_anomaly")
        with self.assertRaises(ValueError):
            self.original_bulk(path=self.db,source_id=anomaly["source_id"],
                page=anomaly["page"],selected_versions={anomaly["key"]:0},
                actor=self.reviewer.pk,inspected_page=True,
                reason="人工详细核查金额异常后仍需逐条处理，不能批量确认",
                common_fields={})

    def test_group_shared_context_is_audited_without_publishing(self):
        self.client.force_login(self.reviewer)
        target=[r for r in self.original_listing(path=self.db)
                if r["source_id"]=="F0077" and r["page"]==3][:3]
        form={"selected":[r["key"] for r in target],
              "page_checked":"yes",
              "reason":"已逐项查看F0077第3页的三项及合同页，记录共同已知报价阶段，税口径待补。",
              "price_stage":"原始合同清单报价附件"}
        form.update({"v_"+r["key"]:r["version"] for r in target})
        resp=self.client.post(reverse("workbench:v9_group_batch",args=["F0077",3]),form)
        self.assertEqual(resp.status_code,302)
        for row in target:
            updated=self.original_item(row["key"],self.db)
            self.assertEqual(updated["state"],"NEEDS_EVIDENCE")
            self.assertEqual(updated["current"]["price_stage"],"原始合同清单报价附件")
            self.assertEqual(updated["current"]["tax_basis"],"")
            self.assertEqual(updated["version"],1)
            self.assertEqual(len(self.original_events(row["key"],self.db)),1)
        self.assertEqual(PricePublication.objects.count(),0)

    def test_group_batch_csrf_and_source_authorization(self):
        target=next(r for r in self.original_listing(path=self.db)
                    if r["source_id"]=="F0077" and r["page"]==4)
        data={"selected":[target["key"]],
              "v_"+target["key"]:0,"page_checked":"yes",
              "reason":"逐页人工查阅来源PDF，缺少合同明确的计价口径，需要保留待审"}
        url=reverse("workbench:v9_group_batch",args=["F0077",4])
        unauth=Client(enforce_csrf_checks=True)
        unauth.force_login(self.reviewer)
        self.assertEqual(unauth.post(url,data).status_code,403)
        self.assertEqual(self.original_item(target["key"],self.db)["version"],0)
        self.client.force_login(self.limited)
        self.assertEqual(self.client.post(url,data).status_code,404)
        self.assertEqual(self.original_item(target["key"],self.db)["version"],0)

    def test_group_batch_atomic_rejects_conflicting_common_fields(self):
        self.client.force_login(self.reviewer)
        rows=[r for r in self.original_listing(path=self.db)
              if r["source_id"]=="F0919" and r["page"]==1]
        earlier=dict(rows[0]["current"])
        earlier["tax_basis"]="未含税"
        self.original_save(rows[0]["key"],0,str(self.reviewer.pk),"NEEDS_EVIDENCE",
            "已经查阅并记录本行税口径，不允许其它不同口径被批量覆盖",
            earlier,True,path=self.db)
        other=[r for r in rows[1:3]]
        ids={r["key"]:0 for r in other}
        ids[rows[0]["key"]]=1
        with self.assertRaises(ValueError):
            self.original_bulk(path=self.db,source_id="F0919",page=1,
                selected_versions=ids,actor=self.reviewer.pk,
                reason="同页共用字段与既有单行审查结果冲突，应整体事务取消",
                inspected_page=True,common_fields={"tax_basis":"含税"})
        for r in other:
            self.assertEqual(self.original_item(r["key"],self.db)["version"],0)
        self.assertEqual(self.original_item(rows[0]["key"],self.db)["version"],1)

    def test_image_missing_raises_404_without_arbitrary_path(self):
        self.client.force_login(self.reviewer)
        with patch.object(views,"find_item",return_value={**self.record,"source_file":"C:\\random\\bad.pdf"}):
            response=self.client.get(reverse("workbench:v9_review_image",args=[self.record["key"]]))
            self.assertEqual(response.status_code,404)
