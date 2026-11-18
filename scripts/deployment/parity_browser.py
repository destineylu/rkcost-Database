"""Real Chrome UI evidence through SSH to the disposable NAS HTTP stack only."""
import base64
from http.cookies import SimpleCookie
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, quote
from playwright.sync_api import sync_playwright

NAS='Navia-LI@100.108.16.51'
ROOT='/volume1/docker/rongke-workbench'
STAGE=ROOT+'/'+os.environ.get('PARITY_STAGE','functional-parity-prep-20261117')
HOST='nanjia-nas.tail449d27.ts.net:8443'
DOMAIN='functional-parity.invalid'
ORIGIN='https://'+DOMAIN
OUT=Path(__file__).resolve().parents[2]/os.environ.get('PARITY_BROWSER_OUT','docs/audit/evidence/browser')
OUT.mkdir(parents=True,exist_ok=True)
def read(command):
    return subprocess.check_output(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10',NAS,command],text=True,encoding='utf-8')
credentials=dict(line.split('=',1) for line in read('cat '+ROOT+'/data/database/initial-login.txt').splitlines())
probe=json.loads(read('cat '+STAGE+'/data/runtime/parity-evidence/probe.json'))
manifest=json.loads(read('cat '+ROOT+'/office-path-prep-20261117/samples/manifest.json'))
# The fixed relay is copied to the new stage and changed only to candidate port.
relay=subprocess.Popen(['ssh','-o','BatchMode=yes',NAS,'docker','exec','-i',os.environ.get('PARITY_WEB','rongke-parity-web-20261117'),'python','/data/runtime/parity-evidence/http-bridge.py'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8',creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
RESUME='--resume' in sys.argv or '--roles-only' in sys.argv
checks=json.loads((OUT/'browser-results.json').read_text(encoding='utf-8'))['checks'] if RESUME else []
def check(name,ok,**details):
    checks.append({'name':name,'passed':bool(ok),**details})
    print(json.dumps(checks[-1],ensure_ascii=False),flush=True)
    if not ok:raise AssertionError(name)
try:
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True,args=['--disable-background-networking'])
        context=browser.new_context(viewport={'width':1440,'height':1100})
        redirects=[]
        def proxy(route):
            req=route.request; url=urlsplit(req.url)
            if url.netloc!=DOMAIN:
                route.abort();return
            headers={k:v for k,v in req.all_headers().items() if k.lower() not in ('host','connection','content-length','x-forwarded-proto','origin','referer')}
            headers.update({'Host':HOST,'X-Forwarded-Proto':'https'})
            if req.method=='POST':
                headers.update({'Origin':'https://'+HOST,'Referer':'https://'+HOST+url.path})
            packet={'method':req.method,'path':url.path+('?'+url.query if url.query else ''),'body':base64.b64encode(req.post_data_buffer).decode() if req.post_data_buffer is not None else None,'headers':headers}
            relay.stdin.write(json.dumps(packet)+'\n');relay.stdin.flush()
            result=json.loads(relay.stdout.readline());body=base64.b64decode(result['body']);out={}
            for name,value in result['headers']:
                if name.lower()=='set-cookie':
                    parsed=SimpleCookie();parsed.load(value)
                    for key,m in parsed.items():
                        context.add_cookies([{'name':key,'value':m.value,'domain':DOMAIN,'path':m['path'] or '/','secure':bool(m['secure']),'httpOnly':bool(m['httponly']),'sameSite':m['samesite'].capitalize() if m['samesite'] else 'Lax'}])
                elif name.lower() not in ('transfer-encoding','connection','keep-alive'):
                    out[name]=value
            if result['status'] in (301,302,303,307,308):
                location=next((v for k,v in result['headers'] if k.lower()=='location'),'')
                redirects.append(location)
                out={k:v for k,v in out.items() if k.lower() not in ('location','content-length','content-encoding')}
                route.fulfill(status=200,headers=out,body=b'Isolated redirect recorded')
            else:
                route.fulfill(status=result['status'],headers=out,body=body)
        context.route('**/*',proxy)
        page=context.new_page()
        page.set_default_timeout(120000)
        def goto(path):
            return page.goto(ORIGIN+path,wait_until='networkidle',timeout=150000)
        def screenshot(name):
            page.screenshot(path=str(OUT/(name+'.png')),full_page=True)
        def login(username,password):
            context.clear_cookies();goto('/login/')
            page.locator('input[name=username]').fill(username)
            page.locator('input[name=password]').fill(password)
            redirects.clear();page.get_by_role('button',name='登录',exact=True).click()
            check('UI login '+username,bool(redirects) and redirects[-1]=='/')
        login(credentials['username'],credentials['password']);credentials.clear()
        if '--roles-only' in sys.argv:
            for user in ['parity-reader','parity-restricted']:
                login(user,'Isolated-parity-fixture-only-2026!')
                goto('/file-library/')
                check('real PDF role isolation '+user,page.locator('#file-results tbody tr').count()==1)
                screenshot(user)
                goto('/file-library/'+probe['samples']['roles']['source']+'/preview/')
                page.locator('.document-page').first.wait_for(state='visible')
                page.wait_for_function("Array.from(document.querySelectorAll('.document-page')).every(i=>i.complete&&i.naturalWidth>0)")
                check('real PDF role preview '+user,page.get_by_role('link',name='原件下载',exact=True).count()==0)
                screenshot(user+'-preview')
                if user=='parity-restricted':
                    response=goto('/file-library/'+probe['samples']['roles']['source']+'/text/')
                    check('real restricted PDF text denied',response.status==403)
            browser.close()
            raise SystemExit(0)
        for label,path,heading in ([] if RESUME else [
            ('home','/',''),('prices','/prices/unified/?q='+quote('拆除'),''),
            ('framework','/framework/',''),('suppliers','/suppliers/',''),
            ('system','/system/settings/',''),('analysis','/analysis/','')]):
            result=goto(path)
            check('actual page rendered '+label,result.status==200 and page.locator('h1').count()>0,heading=page.locator('h1').first.inner_text())
            if label=='suppliers':
                for chart in ['map','trend','ranking']:
                    page.locator('[data-chart="'+chart+'"] canvas').first.wait_for(state='visible')
                check('supplier map trend ranking rendered',True)
                page.locator('[data-rank="count"]').click()
                check('supplier ranking button operates','on' in page.locator('[data-rank="count"]').get_attribute('class'))
            screenshot(label)
        for query in ([] if RESUME else ['A座装修改造','卫生间']):
            goto('/file-library/')
            page.locator('main input[name=q]').fill(query)
            page.get_by_role('button',name='检索',exact=True).click()
            check('UI folder priority '+query,page.locator('#folder-results .contract-folder-entry').count()>0)
            screenshot('search-'+query)
            page.locator('#folder-results').get_by_role('link',name='进入目录').first.click()
            check('UI directory navigation '+query,page.get_by_role('link',name='返回上级',exact=True).count()==1)
            screenshot('folder-'+query)
            page.get_by_role('link',name='返回上级',exact=True).click()
            check('UI parent navigation '+query,page.locator('nav[aria-label="资料目录"]').count()==1)
        goto('/file-library/')
        page.locator('select[name=kind]').select_option('pdf')
        page.get_by_role('button',name='检索',exact=True).click()
        check('UI type filter retained',page.locator('select[name=kind]').input_value()=='pdf' and '.pdf' in page.locator('#file-results').inner_text().lower())
        goto('/file-library/?q='+quote(probe['samples']['contract_number']))
        check('UI real contract lookup',probe['samples']['contract_number'] in page.locator('#file-results').inner_text())
        screenshot('contract-number')
        # Preview an actual registered PDF and DOC; source IDs are read from copied DB.
        rows=json.loads(read('cat '+STAGE+'/evidence/preview-sources.json'))
        for sample in rows:
            if RESUME and sample['kind']!='pdf':
                continue
            base='/file-library/'+sample['id']
            goto(base+'/preview/')
            # The backend's 202 Refresh header drives background Office polling.
            # Wait for the rendered document across these real navigations.
            page.locator('.document-page').first.wait_for(state='visible',timeout=180000)
            check('real preview '+sample['kind'],page.locator('.document-page').count()>0)
            page.wait_for_function("Array.from(document.querySelectorAll('.document-page')).every(i=>i.complete&&i.naturalWidth>0)")
            check('watermarked image loaded '+sample['kind'],page.locator('.document-page').count()>0)
            screenshot('preview-'+sample['kind'])
            with page.expect_download() as download:
                page.get_by_role('link',name='原件下载',exact=True).click()
            file=OUT/('download-'+sample['kind']+sample['suffix'])
            download.value.save_as(str(file))
            import hashlib
            check('download SHA256 '+sample['kind'],hashlib.sha256(file.read_bytes()).hexdigest()==sample['sha'])
            file.unlink()  # Do not package private originals with screenshots.
        # Actual form submission and persistence, isolated manual quote only.
        goto('/quotations/')
        page.locator('#new-quote input[name=name]').fill('【隔离验收】功能等价审计报价')
        page.locator('#new-quote input[name=building]').fill('A座')
        redirects.clear();page.get_by_role('button',name='建立报价并开始编制').click()
        check('quote creation submitted',bool(redirects) and '/quotations/' in redirects[-1])
        quote_url=redirects[-1];goto(quote_url)
        page.get_by_role('link',name='手工添加子目',exact=False).click()
        page.locator('input[name=name]').fill('隔离验收清单项')
        page.locator('input[name=unit]').fill('平方米')
        page.locator('select[name=discipline]').select_option('decoration')
        page.locator('input[name=quantity]').fill('3.25')
        page.locator('input[name=unit_price]').fill('12.34')
        redirects.clear();page.get_by_role('button',name='添加子目并计算报价').click()
        check('manual quote saved',bool(redirects) and '/quotations/' in redirects[-1])
        goto(quote_url)
        check('saved decimal calculation', '40.11' in page.locator('#quote-lines').inner_text())
        screenshot('quote-saved')
        page.get_by_role('link',name='费用测算',exact=True).click()
        check('fee calculator UI available',page.locator('form input').count()>5)
        screenshot('quote-fees')
        goto(quote_url)
        with page.expect_download() as download:
            page.get_by_role('link',name='导出Excel报价书',exact=True).click()
        workbook=OUT/'isolated-quote.xlsx';download.value.save_as(str(workbook))
        # openpyxl is in the project venv, checked by the separate export verifier.
        check('quote Excel exported',workbook.stat().st_size>1000)
        for user in ['parity-reader','parity-restricted']:
            login(user,'Isolated-parity-fixture-only-2026!')
            goto('/file-library/')
            check('UI role exact source isolation '+user,page.locator('#file-results tbody tr').count()==1 and '原件下载' not in page.locator('#file-results').inner_text())
            screenshot(user)
            response=goto('/file-library/'+probe['samples']['roles']['other_source']+'/preview/')
            check('UI other project denied '+user,response.status==403)
        # Restore original employee business pages on real copied contracts.
        business=json.loads(read('cat '+STAGE+'/data/runtime/parity-evidence/final-business.json'))
        login('parity-business-employee','Isolated-parity-fixture-only-2026!')
        goto('/')
        check('employee original business home',page.locator('h1').count()>0 and page.get_by_role('link',name='修改密码',exact=True).count()==1 and '仅包含当前账号已获授权' in page.locator('main').inner_text())
        screenshot('employee-home')
        if business['ledger_id']:
            path='/suppliers/performance/'+business['ledger_id']+'/'
            goto(path)
            check('employee original editable performance form',page.locator('input[name=owner_name]').is_enabled())
            previous=page.locator('input[name=owner_name]').input_value()
            page.locator('input[name=owner_name]').fill('【隔离浏览器验收】经办人')
            redirects.clear();page.get_by_role('button',name='保存',exact=True).click()
            check('employee performance form submitted',bool(redirects))
            goto(path)
            check('employee performance edit persisted',page.locator('input[name=owner_name]').input_value()=='【隔离浏览器验收】经办人')
            screenshot('employee-performance-saved')
            page.locator('input[name=owner_name]').fill(previous)
            page.get_by_role('button',name='保存',exact=True).click();goto(path)
            check('employee copied performance field restored',page.locator('input[name=owner_name]').input_value()==previous)
            page.get_by_role('link',name='发起履约评价',exact=True).click()
            check('employee evaluation entry has authorized contract',page.locator('select[name=contract] option[value="'+business['ledger_id']+'"]').count()==1)
            screenshot('employee-evaluation-entry')
            if business['complete_supplier_authorized']:
                goto('/suppliers/records/'+business['supplier_id']+'/')
                check('employee full original supplier profile',page.locator('main').get_by_text('主体主档',exact=True).count()==1 and page.locator('main').get_by_text('履约事件',exact=True).count()>0)
                screenshot('employee-supplier-profile')
        if business['version_id']:
            goto('/business/contracts/'+business['version_id']+'/controls/')
            check('employee framework control original forms',page.locator('input[name=action][value=allocation]').count()==1)
            screenshot('employee-framework-controls')
        goto('/analytics/')
        check('employee scoped cost indicators',page.locator('h1').count()>0 and page.locator('main form').count()>0)
        screenshot('employee-cost-indicators')
        # Full password UI flow on a disposable restricted account only.
        login('parity-restricted','Isolated-parity-fixture-only-2026!')
        fixture_password='Isolated-parity-fixture-only-2026!'
        updated_password='Isolated-Parity-Changed-Only-2026!'
        for old,new in [(fixture_password,updated_password),(updated_password,fixture_password)]:
            goto('/account/password/')
            page.locator('input[name=old_password]').fill(old)
            page.locator('input[name=new_password1]').fill(new)
            page.locator('input[name=new_password2]').fill(new)
            redirects.clear();page.get_by_role('button',name='确认修改密码',exact=True).click()
            check('isolated password change form submitted',bool(redirects) and redirects[-1]=='/account/password/')
            login('parity-restricted',new)
        goto('/account/password/');screenshot('password-after-relogin')
        browser.close()
finally:
    relay.terminate()
    (OUT/'browser-results.json').write_text(json.dumps({'isolated_stack_only':True,'public_authentication_verified':False,'checks':checks},ensure_ascii=False,indent=2),encoding='utf-8')
