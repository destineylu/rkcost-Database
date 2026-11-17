"""Cross-platform labels and HTTP headers; stored source identities remain unchanged."""
import hashlib
import io
import json
import ntpath
import tempfile
from pathlib import Path
from unittest.mock import patch
import urllib.parse
import zipfile
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from backend.core.models import SourceAsset, SourceOccurrence
from backend.core.document_models import DocumentAccessRule
from backend.workbench import document_display as display
from PIL import Image

class DocumentDisplayTests(SimpleTestCase):
    def test_windows_linux_mixed_unc_and_chinese_names(self):
        for path,expected in [
            (r'D:\程序\database\融科\项目\合同.doc','合同.doc'),
            ('/volume1/private/资料/报价.xlsx','报价.xlsx'),
            (r'D:\程序/database\融科/项目\B座技术标准.doc','B座技术标准.doc'),
            (r'\\nas\share\项目\同名合同.docx','同名合同.docx'),
            (r'C:报价.xls','报价.xls'),('项目/嵌套/中文 文件.docx','中文 文件.docx')]:
            with self.subTest(path=path):self.assertEqual(display.filename(path),expected)

    @override_settings(LEGACY_SOURCE_ROOTS=(r'D:\程序\database\融科',),SOURCE_HOME='/originals',WORKBENCH_ROOT='/data/runtime')
    def test_relative_locations_hide_roots_and_keep_duplicate_context(self):
        self.assertEqual(display.location(r'D:\程序\database\融科\项目A\同名.doc'),'项目A/同名.doc')
        self.assertEqual(display.folder(r'D:\程序/database\融科/项目B\同名.doc'),'项目B')
        self.assertEqual(display.location('/originals/项目/合同.docx'),'项目/合同.docx')
        self.assertEqual(display.location('/data/runtime/document-library/合同.docx'),'document-library/合同.docx')
        self.assertEqual(display.location('/volume1/private/config/合同.doc'),'合同.doc')
        self.assertEqual(display.folder('/volume1/private/config/合同.doc'),'')
        self.assertEqual(display.location(r'Z:\未知路径\合同.doc'),'合同.doc')
        self.assertEqual(display.location('../../private/合同.doc'),'合同.doc')

    def test_header_control_characters_removed_and_root_not_a_filename(self):
        self.assertEqual(display.filename('D:\\资料\\合同\r\n.doc'),'合同.doc')
        self.assertEqual(display.filename('D:\\'),'未命名资料')

@override_settings(DOCUMENT_PERMISSIONS_ENABLED=True,WORKBENCH_MODE='registry')
class DocumentDisplayHttpTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.mapping=self.root/'mapping.json'
        self.override=override_settings(WORKBENCH_ROOT=self.root,NAS_SOURCE_PATH_MAP=self.mapping,
            LEGACY_SOURCE_ROOTS=(r'D:\程序\database\融科',))
        self.override.enable();self.addCleanup(self.override.disable)
        self.admin=get_user_model().objects.create_superuser('display-admin',password='isolated-only-password')
        self.user=get_user_model().objects.create_user('display-reader')
        self.items=[];mapping={}
        for project in ['项目A','项目B']:
            path=self.root/(project+'.docx')
            with zipfile.ZipFile(path,'w') as z:
                z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>隔离合同正文</w:t></w:r></w:p></w:body></w:document>')
            data=path.read_bytes();sha=hashlib.sha256(data).hexdigest()
            asset,_=SourceAsset.objects.get_or_create(sha256=sha,defaults={'size_bytes':len(data),'extension':'.docx'})
            raw='D:\\程序\\database\\融科\\'+project+'\\同名合同.docx'
            occurrence=SourceOccurrence.objects.create(asset=asset,registry_namespace='synthetic',registry_id=project,original_path=raw)
            DocumentAccessRule.objects.create(user=self.user,occurrence=occurrence,actions=['search','preview','copy','download'],effect='allow',reason='isolated labels test',created_by=self.admin)
            mapping[ntpath.normpath(raw).casefold()]=str(path)
            self.items.append((occurrence,path,data))
        self.mapping.write_text(json.dumps(mapping))
        self.client.force_login(self.user)

    def url(self,action,index=0):return '/file-library/'+str(self.items[index][0].pk)+'/'+action+'/'

    def test_library_duplicate_names_have_distinct_locations_and_source_ids(self):
        response=self.client.get('/file-library/',{'q':'同名合同'})
        self.assertEqual(response.status_code,200)
        self.assertContains(response,'同名合同.docx',count=2)
        for item,path,data in self.items:
            self.assertContains(response,str(item.pk));self.assertContains(response,item.registry_id)
        self.assertNotContains(response,'D:\\程序');self.assertNotContains(response,str(self.root))

    def test_preview_copy_and_download_filename_preserve_source_identity(self):
        stream=io.BytesIO();Image.new('RGB',(800,600),'white').save(stream,'PNG');stream.seek(0)
        with patch('backend.workbench.document_views.render_image',return_value=(stream,1)),patch('backend.workbench.office_preview.presentation',return_value={}):
            response=self.client.get(self.url('preview'))
        self.assertEqual(response.status_code,200);self.assertEqual(response.context['filename'],'同名合同.docx')
        self.assertNotContains(response,'D:\\程序');self.assertNotContains(response,str(self.root))
        text=self.client.get(self.url('text'));self.assertContains(text,'同名合同.docx');self.assertContains(text,'隔离合同正文')
        self.assertNotContains(text,'D:\\程序')
        download=self.client.get(self.url('download'));self.assertEqual(download.status_code,200)
        header=urllib.parse.unquote(download['Content-Disposition'])
        self.assertIn("filename*=utf-8''同名合同.docx",header);self.assertNotIn('D:',header);self.assertNotIn('\\',header)
        item,path,data=self.items[0];self.assertEqual(b''.join(download.streaming_content),data)
        item.refresh_from_db();self.assertEqual(item.original_path,'D:\\程序\\database\\融科\\项目A\\同名合同.docx')
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(),item.asset.sha256)

    def test_fulltext_display_does_not_rewrite_permission_identity(self):
        from backend.workbench.document_views import content_hits
        from backend.workbench.document_access import Policy
        item,_,_=self.items[0]
        hit={'sha':item.asset.sha256,'path':item.original_path,'start':1,'loc':'第一段','snippet':'隔离合同正文'}
        with patch('backend.assistant.passages.index_path',return_value=self.mapping),patch('backend.assistant.passages.search',return_value=([hit],{'matched_passages':1})) as search:
            result=content_hits(self.user,Policy(self.user),'合同')
        self.assertEqual(result['hits'][0]['file_name'],'同名合同.docx')
        self.assertEqual(result['hits'][0]['folder'],'项目A')
        self.assertEqual(result['hits'][0]['path'],item.original_path)
        self.assertIn(item.original_path,search.call_args.args[1][item.asset.sha256])
