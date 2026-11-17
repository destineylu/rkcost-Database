"""Office queue security and formula preservation; no live DB, files or network."""
import hashlib
import io
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from django.core.exceptions import ValidationError
from PIL import Image
from backend.workbench import office_preview as office
from backend.workbench.document_render import render_image, document_text
from scripts.office_preview.convert import freeze_xlsx, bounded_zip, UnsafeOffice
from django.test import TestCase, Client

class OfficePreviewTests(SimpleTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.jobs=self.root/'jobs';self.jobs.mkdir()
        (self.jobs/'converter-version').write_text(office.VERSION)
        self.source=self.root/'sample.xlsx';self.source.write_bytes(b'original-office-test')
        self.override=override_settings(OFFICE_PREVIEW_ROOT=self.jobs,OFFICE_PREVIEW_WAIT_SECONDS=.01)
        self.override.enable();self.addCleanup(self.override.disable)

    def cache(self):
        sha=hashlib.sha256(self.source.read_bytes()).hexdigest()
        key=hashlib.sha256((sha+'|.xlsx|'+office.VERSION+'|'+office.PARAMETERS).encode()).hexdigest()
        job=self.jobs/key;job.mkdir()
        Image.new('RGB',(900,650),'white').save(job/'preview.pdf','PDF')
        result={'sha256':sha,'converter':office.VERSION,'parameters':office.PARAMETERS,'pages':1,
            'sheets':[{'name':'报价表','first_page':1,'last_page':1}], 'warnings':['缓存冻结'],
            'pdf_sha256':hashlib.sha256((job/'preview.pdf').read_bytes()).hexdigest()}
        (job/'result.json').write_text(json.dumps(result));return job,result

    def test_cached_pdf_renders_dynamic_user_watermarks(self):
        self.cache()
        a,n=render_image(self.source,1,'user-A');b,m=render_image(self.source,1,'user-B')
        self.assertEqual((n,m),(1,1));self.assertNotEqual(a.getvalue(),b.getvalue())
        self.assertTrue(a.getvalue().startswith(b'\x89PNG'))
        self.assertEqual(self.source.read_bytes(),b'original-office-test')

    def test_sheet_mapping_and_pagination_notice(self):
        self.cache();d=office.presentation(self.source,1)
        self.assertEqual(d['preview_sheet']['name'],'报价表');self.assertEqual(d['preview_warnings'],['缓存冻结'])

    def test_modified_cached_pdf_rejected(self):
        job,_=self.cache();(job/'preview.pdf').write_bytes(b'tampered')
        with self.assertRaises(ValidationError):office.converted(self.source)

    def test_converter_version_mismatch_rejected(self):
        job,result=self.cache();result['converter']='old';(job/'result.json').write_text(json.dumps(result))
        with self.assertRaises(ValidationError):office.converted(self.source)

    def test_failure_never_falls_back_to_extracted_text(self):
        with patch('backend.workbench.document_render.document_text',side_effect=AssertionError('text must not be called')):
            with self.assertRaises(ValidationError):render_image(self.source,1,'user')

    def test_no_converter_returns_explicit_error(self):
        with override_settings(OFFICE_PREVIEW_ROOT=None):
            with self.assertRaisesMessage(ValidationError,'未配置'):render_image(self.source,1,'user')

    def test_size_limit_before_queue_copy(self):
        with self.source.open('wb') as f:f.truncate(41*1024*1024)
        with self.assertRaisesMessage(ValidationError,'40MB'):office.converted(self.source)
        self.assertEqual([p.name for p in self.jobs.iterdir()],['converter-version'])

    def test_timeout_is_bounded_and_input_verified(self):
        with self.assertRaisesMessage(office.OfficePending,'后台生成'):office.converted(self.source)
        job=next(p for p in self.jobs.iterdir() if p.is_dir());self.assertEqual((job/'source.xlsx').read_bytes(),self.source.read_bytes())
        req=json.loads((job/'request.json').read_text());self.assertNotIn('path',req)

    def test_pdf_and_image_do_not_require_converter(self):
        for ext in ('.pdf','.png'):
            p=self.root/('regression'+ext);Image.new('RGB',(800,600),'blue').save(p)
            with patch.object(office,'converted',side_effect=AssertionError('must not call Office')):
                stream,total=render_image(p,1,'user');self.assertEqual(total,1);self.assertTrue(stream.read().startswith(b'\x89PNG'))

    def xlsx(self,cache):
        p=self.root/'formula.xlsx'
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" s="4"><f>10+20</f>'+cache+'</c></row></sheetData></worksheet>')
        return p

    def test_formula_frozen_to_original_cache_not_recomputed(self):
        p=self.xlsx('<v>999</v>');before=p.read_bytes();out=self.root/'frozen.xlsx'
        self.assertEqual(freeze_xlsx(p,out),1)
        with zipfile.ZipFile(out) as z:
            text=z.read('xl/worksheets/sheet1.xml').decode();self.assertNotIn('10+20',text);self.assertIn('999',text);self.assertIn('s="4"',text)
        self.assertEqual(p.read_bytes(),before)

    def test_missing_formula_cache_is_explicit_failure(self):
        with self.assertRaisesMessage(UnsafeOffice,'公式缓存'):freeze_xlsx(self.xlsx('<v/>'),self.root/'bad.xlsx')

    def test_external_relationship_rejected(self):
        p=self.root/'external.docx'
        with zipfile.ZipFile(p,'w') as z:z.writestr('word/_rels/document.xml.rels','<Relationships><Relationship TargetMode="External" Target="file:///jobs/secret"/></Relationships>')
        with self.assertRaisesMessage(UnsafeOffice,'外部链接'):bounded_zip(p)

    def test_copy_text_is_independent(self):
        import openpyxl
        p=self.root/'text.xlsx';book=openpyxl.Workbook();book.active['A1']='可复制内容';book.save(p)
        self.assertIn('可复制内容',document_text(p))

    def test_page_limit_still_applies(self):
        with self.assertRaisesMessage(ValidationError,'页码'):render_image(self.source,201,'user')

@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True,WORKBENCH_MODE='registry')
class OfficePermissionIntegrationTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from backend.core.models import SourceAsset,SourceOccurrence
        from backend.core.document_models import DocumentAccessRule
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.jobs=self.root/'jobs';self.jobs.mkdir()
        (self.jobs/'converter-version').write_text(office.VERSION)
        self.override=override_settings(WORKBENCH_ROOT=self.root,OFFICE_PREVIEW_ROOT=self.jobs)
        self.override.enable();self.addCleanup(self.override.disable)
        self.path=self.root/'quote.xlsx';self.path.write_bytes(b'isolated-fake-office-source')
        sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        asset=SourceAsset.objects.create(sha256=sha,size_bytes=self.path.stat().st_size,extension='.xlsx')
        self.item=SourceOccurrence.objects.create(asset=asset,registry_namespace='synthetic',registry_id='office-test',original_path=str(self.path))
        self.admin=get_user_model().objects.create_superuser('office-admin',password='isolated-only-password')
        self.reader=get_user_model().objects.create_user('office-reader')
        self.other=get_user_model().objects.create_user('office-other')
        self.rule=DocumentAccessRule.objects.create(user=self.reader,occurrence=self.item,actions=['preview'],effect='allow',reason='isolated test',created_by=self.admin)
        key=hashlib.sha256((sha+'|.xlsx|'+office.VERSION+'|'+office.PARAMETERS).encode()).hexdigest()
        job=self.jobs/key;job.mkdir();Image.new('RGB',(900,650),'white').save(job/'preview.pdf','PDF')
        (job/'result.json').write_text(json.dumps({'sha256':sha,'converter':office.VERSION,'parameters':office.PARAMETERS,'pages':1,
            'sheets':[{'name':'汇总表','first_page':1,'last_page':1}],'warnings':['缓存冻结'],
            'pdf_sha256':hashlib.sha256((job/'preview.pdf').read_bytes()).hexdigest()}))
        self.base='/file-library/'+str(self.item.pk)
        self.client.force_login(self.reader)

    def test_office_preview_only_cannot_get_text_original_or_base_pdf(self):
        page=self.client.get(self.base+'/preview/');self.assertEqual(page.status_code,200)
        self.assertContains(page,'汇总表');self.assertContains(page,'缓存冻结')
        token=page.context['token'];response=self.client.get(self.base+'/image/',{'token':token})
        self.assertEqual(response.status_code,200);self.assertTrue(b''.join(response.streaming_content).startswith(b'\x89PNG'))
        for path in [self.base+'/download/',self.base+'/text/']:
            self.assertEqual(self.client.get(path).status_code,403)
        for path in ['/office-jobs/preview.pdf','/media/office-preview/preview.pdf']:
            self.assertEqual(self.client.get(path).status_code,404)

    def test_new_cache_does_not_bypass_user_or_revoked_permission(self):
        from django.utils import timezone
        token=self.client.get(self.base+'/preview/').context['token']
        other=Client();other.force_login(self.other)
        self.assertEqual(other.get(self.base+'/image/',{'token':token}).status_code,403)
        self.rule.revoked_at=timezone.now();self.rule.save(update_fields=['revoked_at'])
        self.assertEqual(self.client.get(self.base+'/image/',{'token':token}).status_code,403)

    def test_cached_preview_still_checks_original_sha(self):
        self.path.write_bytes(b'changed-original')
        self.assertEqual(self.client.get(self.base+'/preview/').status_code,404)

    def test_pending_conversion_has_bounded_retry_without_text_fallback(self):
        import shutil
        for job in self.jobs.iterdir():
            if job.is_dir():shutil.rmtree(job)
        with override_settings(OFFICE_PREVIEW_WAIT_SECONDS=.01):
            response=self.client.get(self.base+'/preview/')
        self.assertEqual(response.status_code,202)
        self.assertEqual(response['Retry-After'],'5')
        self.assertContains(response,'正在生成排版预览',status_code=202)
