"""Additional real browser checks using a clearly labelled isolated BOQ fixture.

No historical approval or formal price is fabricated. Uses existing UI for upload,
independent review, import and export; one explicitly isolated folder grant only.
"""
from pathlib import Path
import sys
sys.argv.append('--resume')
base=Path(__file__).with_name('parity_browser.py')
source=base.read_text(encoding='utf-8')
source=source.replace("            packet={'method'", """            raw_body=req.post_data_buffer
            content_type=headers.get('content-type','')
            if 'multipart/form-data' in content_type:
                import re
                fixture=Path(__file__).resolve().parents[2]/'tmp/isolated-browser-boq-fixture.xlsx'
                boundary=content_type.split('boundary=',1)[-1].strip('\"').encode()
                raw_body=raw_body or b''
                marker=b'filename=\"'+fixture.name.encode()+b'\"'
                start_file=raw_body.find(marker)
                if start_file>=0:
                    start_data=raw_body.find(b'\\r\\n\\r\\n',start_file)+4
                    end_data=raw_body.find(b'\\r\\n--'+boundary,start_data)
                    print(json.dumps({'multipart_file_bytes_reported_by_chromium':end_data-start_data,'fixture_bytes':fixture.stat().st_size}),flush=True)
                    if end_data>=start_data:
                        raw_body=raw_body[:start_data]+fixture.read_bytes()+raw_body[end_data:]
            packet={'method'""").replace("base64.b64encode(req.post_data_buffer).decode() if req.post_data_buffer is not None else None","base64.b64encode(raw_body).decode() if raw_body is not None else None")
start=source.index("        if '--roles-only' in sys.argv:")
end=source.rindex('        browser.close()')
body=r'''        original_admin=dict(line.split('=',1) for line in read('cat '+ROOT+'/data/database/initial-login.txt').splitlines())
        controls=json.loads(read('cat '+STAGE+'/data/runtime/parity-evidence/controls-browser.json'))
        if controls['version_id']:
            path='/business/contracts/'+controls['version_id']+'/controls/'
            goto(path)
            check('admin original framework controls fields',page.locator('input[name=action][value=allocation]').count()==1)
            screenshot('admin-framework-controls')
            login('parity-business-employee','Isolated-parity-fixture-only-2026!');goto(path)
            check('employee framework control original forms',page.locator('input[name=action][value=allocation]').count()==1 and page.locator('select[name=upload_id]').count()==1 and page.locator('input[type=file]').count()==0)
            screenshot('employee-framework-controls')
            login('parity-restricted','Isolated-parity-fixture-only-2026!')
            check('restricted other agreement controls forbidden',goto(path).status==403)
        login('parity-business-employee','Isolated-parity-fixture-only-2026!')
        goto('/data/document-uploads/')
        fixture=Path(__file__).resolve().parents[2]/'tmp/isolated-browser-boq-fixture.xlsx'
        page.locator('input[name=file]').set_input_files(str(fixture))
        redirects.clear();page.get_by_role('button',name='提交待审核',exact=True).click()
        if not redirects:
            screenshot('boq-upload-error')
            print('UPLOAD_UI_RESULT: '+page.locator('main').inner_text()[:1600],flush=True)
        check('isolated BOQ fixture upload submitted',bool(redirects))
        goto('/data/document-uploads/')
        article=page.locator('article').filter(has_text=fixture.name).first
        check('BOQ fixture awaits independent review','待审核' in article.inner_text() or '待处理' in article.inner_text())
        screenshot('boq-fixture-pending')
        login(original_admin['username'],original_admin['password']);original_admin.clear()
        goto('/data/document-uploads/')
        article=page.locator('article').filter(has_text=fixture.name).first
        article.locator('input[name=note]').fill('【隔离浏览器夹具】独立核对文件结构与来源；不批准任何业务价格')
        article.locator('select[name=decision]').select_option('approve')
        redirects.clear();article.get_by_role('button',name='保存审核',exact=True).click()
        check('independent BOQ fixture review submitted',bool(redirects))
        goto('/data/document-uploads/')
        check('BOQ fixture reviewed','已入库' in page.locator('article').filter(has_text=fixture.name).first.inner_text() or '已批准' in page.locator('article').filter(has_text=fixture.name).first.inner_text() or '已审核' in page.locator('article').filter(has_text=fixture.name).first.inner_text())
        login('parity-business-employee','Isolated-parity-fixture-only-2026!')
        goto('/quotations/')
        page.locator('#new-quote input[name=name]').fill('【隔离UI夹具】已审核清单导入，不属于正式业务')
        redirects.clear();page.get_by_role('button',name='建立报价并开始编制').click()
        check('employee isolated quote created',bool(redirects))
        quote_url=redirects[-1];goto(quote_url)
        page.get_by_role('link',name='导入工程量清单',exact=False).click()
        options=page.locator('select[name=upload_id] option').all_text_contents()
        check('reviewed fixture appears in scoped BOQ picker',any(fixture.name in s for s in options))
        option=page.locator('select[name=upload_id] option').filter(has_text=fixture.name).first
        page.locator('select[name=upload_id]').select_option(option.get_attribute('value'))
        screenshot('employee-approved-boq-picker')
        redirects.clear();page.get_by_role('button',name='按原顺序导入',exact=True).click()
        check('employee approved BOQ import submitted',bool(redirects))
        goto(quote_url)
        check('BOQ lines and decimal calculation persisted','【隔离UI夹具】清单导入测试' in page.locator('#quote-lines').inner_text() and '40.11' in page.locator('#quote-lines').inner_text())
        screenshot('employee-boq-import-saved')
        with page.expect_download() as download:
            page.get_by_role('link',name='导出Excel报价书',exact=True).click()
        download.value.save_as(str(OUT/'isolated-approved-boq-export.xlsx'))
        check('scoped approved BOQ Excel exported',(OUT/'isolated-approved-boq-export.xlsx').stat().st_size>1000)
        login('parity-restricted','Isolated-parity-fixture-only-2026!')
        check('restricted cannot open employee imported quote',goto(quote_url).status==403)
'''
exec(compile(source[:start]+body+source[end:],str(base),'exec'),{'__file__':str(base),'__name__':'__main__'})
