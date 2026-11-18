import copy
import hashlib
import io
import json
from pathlib import Path
import subprocess
import os
from types import SimpleNamespace
import tempfile
from unittest.mock import patch
from PIL import Image
import pypdfium2 as pdfium
from django.contrib.auth.models import Permission, User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from backend.core.models import (SourceAsset,SourceOccurrence,SourceGrant,Evidence,ExtractionSnapshot,
    PriceRevision,PricePublication,AuditEvent)
from backend.ingestion.storage import LocalStorage, IngestionError
from backend.ingestion.ocr_adapter import (DerivedStore,WindowsOCR,render_page,crop_region,split_columns,
    words_on_page,numeric_diagnostic,validate_result,persist_snapshot,open_preview)


def pdf_bytes():
    buffer=io.BytesIO()
    with pdfium.PdfDocument.new() as document:
        page=document.new_page(100,100);page.close();document.save(buffer)
    return buffer.getvalue()


class OCRGeometryTests(SimpleTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.store=DerivedStore(Path(self.tmp.name)/'derived')
        self.page=self.store.put(Image.new('RGB',(110,60),'white'))
        self.page.update(page=1)

    def test_content_deduplication_and_corruption_never_overwritten(self):
        self.assertEqual(self.store.put(Image.new('RGB',(110,60),'white')), {k:v for k,v in self.page.items() if k!='page'})
        path=self.store.open(self.page);path.write_bytes(b'broken')
        with self.assertRaises(IngestionError) as e:self.store.put(Image.new('RGB',(110,60),'white'))
        self.assertEqual(e.exception.code,'derived_corrupt');self.assertEqual(path.read_bytes(),b'broken')

    def test_derived_path_and_hash_injection_rejected(self):
        for key in ['../source.pdf',str(Path(self.tmp.name)/'x'),'png/xx/other.png']:
            with self.assertRaises(IngestionError):self.store.open({**self.page,'key':key})
        with self.assertRaises(IngestionError):self.store.open({**self.page,'sha256':'../escape'})

    def test_stale_roi_dimension_rejected(self):
        with self.assertRaises(IngestionError) as e:crop_region(self.page,[0,0,20,20],2,self.store,[100,60])
        self.assertEqual(e.exception.code,'roi_page_size_mismatch')

    def test_roi_bounds_boolean_nonfinite_scale_rejected(self):
        for rect in [[-1,0,10,10],[0,0,111,10],[5,5,5,10],[True,0,10,10]]:
            with self.assertRaises(IngestionError):crop_region(self.page,rect,2,self.store,[110,60])
        for scale in [float('nan'),float('inf'),0,5,True]:
            with self.assertRaises(IngestionError):crop_region(self.page,[0,0,10,10],scale,self.store,[110,60])

    def test_real_blank_pdf_render_and_invalid_pdf_page(self):
        page=render_page(io.BytesIO(pdf_bytes()),1,self.store)
        self.assertEqual([page['width'],page['height']],[300,300]);self.assertEqual(page['scale'],3)
        for number in [0,True,2]:
            with self.assertRaises(IngestionError):render_page(io.BytesIO(pdf_bytes()),number,self.store)
        with self.assertRaises(IngestionError):render_page(io.BytesIO(b'broken'),1,self.store)

    def test_rounded_resize_back_projection_uses_actual_xy(self):
        crop=crop_region(self.page,[10,10,27,23],1.5,self.store,[110,60])
        result={'state':'recognized','lines':[{'words':[{'text':'x','x':0,'y':0,'width':crop['width'],'height':crop['height']}]}]}
        self.assertEqual(words_on_page(result,crop)[0]['box_page_pixels'],[10,10,27,23])

    def test_cross_column_word_is_not_assigned_to_a_price_by_center(self):
        crop=crop_region(self.page,[0,0,100,20],1,self.store,[110,60])
        result={'state':'recognized','lines':[{'words':[{'text':'540.00','x':79,'y':3,'width':12,'height':5},
            {'text':'0.00','x':82,'y':9,'width':5,'height':5}]}]}
        columns=split_columns(result,crop,list(range(0,101,10)))
        self.assertEqual(columns['raw_columns']['unit_price_E'],'0.00')
        self.assertEqual(len(columns['cross_column_words']),1)
        self.assertIsNone(columns['raw_columns']['unit'])

    def test_columns_validate_monotonic_borders_and_cover_roi(self):
        crop=crop_region(self.page,[0,0,100,20],1,self.store,[110,60])
        for borders in [[0,10],list(range(1,102,10)),[0]*11]:
            with self.assertRaises(IngestionError):split_columns({'state':'failed'},crop,borders)

    def test_decimal_syntax_does_not_fix_digits_commas_or_missing_prices(self):
        for text in [None,'','540,00','54O.00','540','510.00\n9','-10.00','NaN']:
            self.assertIsNone(numeric_diagnostic(text))
        self.assertEqual(numeric_diagnostic('０．００'),'0.00')
        self.assertEqual(numeric_diagnostic('510.00'),'510.00') # No guessing 540.

    def test_invalid_ocr_dimensions_boxes_and_state_rejected(self):
        result={'state':'recognized','text':'','width':110,'height':60,'lines':[]}
        validate_result(result,self.page)
        for update in [{'width':109},{'state':'approved'},{'lines':[{'words':[{'text':'x','x':float('nan'),'y':0,'width':1,'height':1}]}]},
            {'lines':[{'words':[{'text':'x','x':109,'y':0,'width':3,'height':1}]}]}]:
            with self.assertRaises(IngestionError):validate_result({**result,**update},self.page)

    def test_provider_rejects_bad_response_job_ids(self):
        provider=WindowsOCR(self.store)
        with patch.object(provider,'_run',return_value={'results':[{'id':'unexpected','state':'failed'}]}):
            with self.assertRaises(IngestionError) as e:provider.recognize([{'id':'row','image':self.page}])
        self.assertEqual(e.exception.code,'ocr_response_job_mismatch')

    def test_provider_batch_limits_and_duplicate_ids(self):
        provider=WindowsOCR(self.store);job={'id':'same','image':self.page}
        for jobs in [[],[job,job],[job]*9]:
            with self.assertRaises(IngestionError):provider.recognize(jobs)

    def test_provider_timeout_is_quarantined_and_request_removed(self):
        provider=WindowsOCR(self.store)
        with patch('backend.ingestion.ocr_adapter.os',SimpleNamespace(name='nt',environ=os.environ)),patch('backend.ingestion.ocr_adapter.subprocess.run',side_effect=subprocess.TimeoutExpired('fixture',1)):
            with self.assertRaises(IngestionError) as e:provider._run({'jobs':[]})
        self.assertEqual(e.exception.code,'local_ocr_timeout')
        self.assertEqual(list((self.store.root/'requests').glob('*.json')),[])

    def test_provider_process_error_returns_no_paths(self):
        provider=WindowsOCR(self.store)
        with patch('backend.ingestion.ocr_adapter.os',SimpleNamespace(name='nt',environ=os.environ)),patch('backend.ingestion.ocr_adapter.subprocess.run',return_value=subprocess.CompletedProcess('fixture',1,b'',b'private path')):
            with self.assertRaises(IngestionError) as e:provider.capability()
        self.assertEqual(str(e.exception),'local_ocr_process_failed')


class OCRSnapshotTests(TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name);self.storage=LocalStorage(root/'sources');self.store=DerivedStore(root/'images')
        original=root/'original';original.mkdir();raw=pdf_bytes();(original/'p.pdf').write_bytes(raw)
        sha=hashlib.sha256(raw).hexdigest();key,_=self.storage.ingest(original,{'path':'p.pdf','bytes':len(raw),'sha256':sha,'extension':'.pdf'})
        asset=SourceAsset.objects.create(sha256=sha,size_bytes=len(raw),extension='.pdf',storage_key=key,verified_sha256=sha)
        self.occurrence=SourceOccurrence.objects.create(asset=asset,registry_namespace='fixture',registry_id='1',original_path='p.pdf')
        self.actor=User.objects.create_user(username='fixture-ocr')
        self.actor.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='add_extractionsnapshot'))
        page=self.store.put(Image.new('RGB',(20,20),'white'));page.update(page=1)
        crop=crop_region(page,[0,0,20,20],1,self.store,[20,20])
        self.payload={'state':'partial','business_approved':False,'input_sha256':sha,'parser_version':'fixture-T08',
            'rows':[{'sample_id':'row1','expected_code':'3.188','page':1,'page_image':page,'row_crop':crop,
                'row_ocr':{'text':'510.00','state':'recognized'}}]}
        self.viewer=User.objects.create_user(username='fixture-viewer')

    def save_snapshot(self,payload=None,actor=None):
        return persist_snapshot(self.occurrence,actor=actor or self.actor,storage=self.storage,payload=payload or self.payload)

    def proof(self):self.save_snapshot();return Evidence.objects.get(extraction_method='local_ocr_candidate')

    def test_replay_preserves_snapshot_evidence_audit_counts(self):
        snapshot=self.save_snapshot();counts=(ExtractionSnapshot.objects.count(),Evidence.objects.count(),AuditEvent.objects.count())
        self.assertEqual(self.save_snapshot().id,snapshot.id)
        self.assertEqual(counts,(ExtractionSnapshot.objects.count(),Evidence.objects.count(),AuditEvent.objects.count()))

    def test_changed_payload_same_version_rejected(self):
        self.save_snapshot();changed=copy.deepcopy(self.payload);changed['rows'][0]['row_ocr']['text']='540.00'
        with self.assertRaises(IngestionError) as e:self.save_snapshot(payload=changed)
        self.assertEqual(e.exception.code,'ocr_snapshot_version_conflict')

    def test_partial_and_unapproved_required_and_source_hash_matches(self):
        for update in [{'state':'parsed'},{'business_approved':True},{'input_sha256':'f'*64}]:
            with self.assertRaises(IngestionError):self.save_snapshot(payload={**self.payload,**update})

    def test_technical_permission_required_and_business_tables_unchanged(self):
        with self.assertRaises(IngestionError):self.save_snapshot(actor=self.viewer)
        self.save_snapshot();self.assertEqual((SourceGrant.objects.count(),PriceRevision.objects.count(),PricePublication.objects.count()),(0,0,0))

    def test_source_corruption_rejected_even_on_replay(self):
        self.save_snapshot();(self.storage.root/self.occurrence.asset.storage_key).write_bytes(b'broken')
        with self.assertRaises(IngestionError) as e:self.save_snapshot()
        self.assertEqual(e.exception.code,'controlled_copy_corrupt')

    def test_crop_requires_occurrence_grant_no_superuser_bypass(self):
        proof=self.proof();self.viewer.is_superuser=True;self.viewer.save()
        for identifier in [proof.id,'bad-id']:
            with self.assertRaises(IngestionError) as e:open_preview(identifier,user=self.viewer,store=self.store)
            self.assertEqual(e.exception.code,'evidence_unavailable')
        SourceGrant.objects.create(user=self.viewer,occurrence=self.occurrence)
        with open_preview(proof.id,user=self.viewer,store=self.store) as f:self.assertTrue(f.read().startswith(b'\x89PNG'))

    def test_grant_revoked_or_database_user_disabled_blocks_preview(self):
        proof=self.proof();grant=SourceGrant.objects.create(user=self.viewer,occurrence=self.occurrence)
        grant.revoked_at=timezone.now();grant.save()
        with self.assertRaises(IngestionError):open_preview(proof.id,user=self.viewer,store=self.store)
        grant.revoked_at=None;grant.save();User.objects.filter(pk=self.viewer.pk).update(is_active=False)
        with self.assertRaises(IngestionError):open_preview(proof.id,user=self.viewer,store=self.store)

    def test_same_hash_other_occurrence_does_not_inherit_preview_permission(self):
        proof=self.proof()
        other=SourceOccurrence.objects.create(asset=self.occurrence.asset,registry_namespace='fixture',registry_id='2',original_path='same.pdf')
        SourceGrant.objects.create(user=self.viewer,occurrence=other)
        with self.assertRaises(IngestionError):open_preview(proof.id,user=self.viewer,store=self.store)

    def test_tampered_snapshot_or_image_rejected(self):
        proof=self.proof();SourceGrant.objects.create(user=self.viewer,occurrence=self.occurrence)
        self.store.open(self.payload['rows'][0]['row_crop']).write_bytes(b'broken')
        with self.assertRaises(IngestionError) as e:open_preview(proof.id,user=self.viewer,store=self.store)
        self.assertEqual(e.exception.code,'derived_corrupt')
        ExtractionSnapshot.objects.all().update(payload={'state':'partial'})
        with self.assertRaises(IngestionError) as e:open_preview(proof.id,user=self.viewer,store=self.store)
        self.assertEqual(e.exception.code,'ocr_snapshot_corrupt')

    def test_ocr_candidate_cannot_supply_approved_price_evidence(self):
        from scripts.model.map_candidates import seed_candidates
        from backend.core.models import publication_blockers
        seed_candidates();price=PriceRevision.objects.first();proof=self.proof()
        price.field_evidence={'price':str(proof.id)}
        self.assertIn('field_evidence_incomplete_extraction:price',publication_blockers(price))
