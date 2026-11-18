"""Chrome checks against the isolated NAS candidate via the existing relay."""
from pathlib import Path
base=Path(__file__).with_name('parity_browser.py')
source=base.read_text(encoding='utf-8')
start=source.index('credentials=dict')
end=source.index('# The fixed relay')
source=source[:start]+source[end:]
start=source.index("        login(credentials")
end=source.index('        browser.close()',source.rindex('        goto(\'/account/password/\')'))
body=r'''        f=json.loads(read('cat '+STAGE+'/data/runtime/parity-evidence/last-fixture.json'))
        secret='Isolated-parity-fixture-only-2026!'
        employee='parity-last-employee'
        login(employee,secret)
        goto(f['work'])
        pick=page.locator('select[name=upload_id]')
        check('30 selected project file only',pick.locator('option[value="'+f['upload']+'"]').count()==1 and pick.locator('option[value="'+f['foreign_upload']+'"]').count()==0)
        def forbidden_form(selector, changes):
            response=None
            with page.expect_navigation() as nav:
                page.locator(selector).evaluate("""(form, changes) => {
                    for(const [key,val] of Object.entries(changes)){
                        for(const old of Array.from(form.elements).filter(n=>n.name===key))old.remove();
                        for(const v of Array.isArray(val)?val:[val]){
                            const field=document.createElement('input');field.type='hidden';field.name=key;field.value=v;form.append(field);
                        }
                    }
                    form.submit();
                }""",changes)
            response=nav.value
            return response and response.status==403
        check('30 cross-project upload denied',forbidden_form('form:has(select[name=upload_id])',{'upload_id':f['foreign_upload']}))
        goto(f['work']);page.select_option('select[name=upload_id]',f['upload'])
        redirects.clear();page.get_by_role('button',name='上传并预览工程量清单').click()
        check('30 approved attachment preview submitted',bool(redirects))
        preview=redirects[-1];goto(preview)
        check('30 preview reads measured quantity',page.locator('input[name=quantity_1]').input_value()=='4.5')
        screenshot('30-quantity-preview')
        page.fill('input[name=work_key]','ISOLATED-BROWSER-LAST-WORK')
        page.fill('input[name=project_name]','隔离验收维修项目')
        page.fill('input[name=work_date]','2026-10-25')
        page.select_option('select[name=publication_1]',f['pub'])
        page.fill('textarea[name=reason]','隔离验收已核对工作表工程量和价格依据')
        page.check('input[name=checked]')
        page.check('input[name=simulated_business]')
        redirects.clear();page.get_by_role('button',name='保存正式工单草稿').click()
        check('30 work draft save',bool(redirects),message='' if redirects else page.locator('.notice.warning').all_text_contents())
        work=redirects[-1];goto(work)
        check('30 draft reopened', 'ISOLATED-BROWSER-LAST-WORK' in page.locator('main').inner_text() and '4.5' in page.locator('main').inner_text())
        page.fill('textarea[name=reason]','隔离验收提交原始工程量供独立核查')
        redirects.clear();page.get_by_role('button',name='提交工程量审核').click()
        check('30 submit for independent review',bool(redirects))
        login(f['reviewer'],secret);goto(work)
        page.fill('textarea[name=reason]','隔离验收独立复核了原件定位与工程量')
        redirects.clear();page.get_by_role('button',name='独立确认工程量').click()
        check('30 independent reviewer submitted',bool(redirects))
        goto(work)
        check('30 reviewed result reopens',not page.get_by_role('button',name='独立确认工程量').count())
        screenshot('30-work-reviewed')
        login(employee,secret);goto('/suppliers/admissions/new/')
        check('45 cross-project attachment absent',page.locator('select[name=scope_uploads] option[value="'+f['foreign_upload']+'"]').count()==0)
        form='form:has(select[name=scope_uploads])'
        check('45 cross-project draft denied',forbidden_form(form,{'action':'save','name':'隔离越权申请','scope_uploads':f['foreign_upload'],'scope_reviewers':str(f['reviewer_id'])}))
        goto('/suppliers/admissions/new/')
        def applicant_fields(name):
            page.fill(form+' input[name=name]',name)
            page.select_option('select[name=scope_uploads]',[f['upload']])
            page.select_option('select[name=scope_reviewers]',[str(f['reviewer_id'])])
        applicant_fields('隔离浏览器准入申请')
        redirects.clear();page.get_by_role('button',name='保存并检查').click()
        check('45 draft saved',bool(redirects))
        admission=redirects[-1];goto(admission)
        check('45 draft reopened',page.locator(form+' input[name=name]').input_value()=='隔离浏览器准入申请')
        redirects.clear();page.get_by_role('button',name='提交独立资料复核').click()
        check('45 applicant submits document review',bool(redirects))
        login(f['reviewer'],secret);goto(admission)
        page.fill('textarea[name=review_note]','隔离验收退回补充核查依据说明')
        redirects.clear();page.get_by_role('button',name='退回补正').click()
        check('45 independent correction requested',bool(redirects))
        login(employee,secret);goto(admission)
        check('45 correction instructions persist','隔离验收退回补充核查依据说明' in page.locator('main').inner_text())
        applicant_fields('隔离浏览器准入申请已补正')
        page.fill('input[name=internal_code_reason]','隔离验收主体使用测试内部编码')
        page.check('input[name=categories][value="03-01"]')
        page.select_option('select[name=risk_level]','low')
        page.select_option('select[name=conclusion]','trial')
        page.select_option('select[name=ex_type]','none')
        page.select_option('select[name=v_method]','visit')
        for field in page.locator('select[name^="pq_"]').all():field.select_option('pass')
        for field in page.locator('input[name^="pqe_"]').all():field.fill('隔离验收逐项核对附件')
        redirects.clear();page.get_by_role('button',name='提交独立资料复核').click()
        check('45 correction resubmitted',bool(redirects))
        login(f['reviewer'],secret);goto(admission)
        page.fill('textarea[name=review_note]','隔离验收资料补齐并完成独立复核')
        redirects.clear();page.get_by_role('button',name='资料已复核').click()
        check('45 independent document review saved',bool(redirects))
        login(employee,secret);goto(admission)
        check('45 review and correction reopen','隔离验收资料补齐并完成独立复核' in page.locator('main').inner_text() and page.locator(form+' input[name=name]').input_value()=='隔离浏览器准入申请已补正')
        screenshot('45-admission-reviewed')
        redirects.clear();page.get_by_role('button',name='提交入库审批').click()
        check('45 formal submit attempt reached server',bool(redirects))
        goto(admission)
        check('45 formal submission requires real authority chain','尚未按公司授权配置' in page.locator('main').inner_text())
        screenshot('45-formal-chain-required')
        goto('/data/pending/')
        check('65 standard queue supplier and candidate scope','隔离浏览器准入申请已补正' in page.locator('main').inner_text() and '隔离待处理 last-project-a.xlsx' in page.locator('main').inner_text() and '隔离待处理 last-project-b.xlsx' not in page.locator('main').inner_text())
        screenshot('65-scoped-queue')
        candidate_form='form:has(input[name=selected])'
        check('65 mixed cross-project preflight rejects all',forbidden_form(candidate_form,{'action':'return','selected':[f['candidate'],f['foreign_candidate']]}))
        goto('/data/pending/')
        page.locator('input[name=selected][value="'+f['candidate']+'"]').check()
        redirects.clear();page.get_by_role('button',name='所选暂不入台账').click()
        check('65 candidate disposition saved',bool(redirects))
        detail='/business/master-data/'+f['candidate']+'/'
        goto(detail)
        check('65 disposition reopened','暂不入台账' in page.locator('main').inner_text())
        screenshot('65-candidate-disposition')
        check('65 scoped price quality reachable',goto('/price-candidates/native-excel/quality/').status==200)
        goto('/suppliers/history/')
        check('65 historical queue is scoped','隔离历史待处理 last-project-a.xlsx' in page.locator('main').inner_text() and '隔离历史待处理 last-project-b.xlsx' not in page.locator('main').inner_text())
        history_path='/suppliers/history/'+f['history']+'/'
        check('65 authorized historical detail reopens',goto(history_path).status==200 and '隔离历史待处理 last-project-a.xlsx' in page.locator('h1').inner_text())
        check('65 direct foreign history denied',goto('/suppliers/history/'+f['foreign_history']+'/').status==403)
        check('65 historical amount queue reachable',goto('/suppliers/history/amounts/').status==200)
        login('parity-last-other-project',secret)
        for scope,path in [('30',work),('45',admission),('65',detail)]:
            check(scope+' other project GET denied',goto(path).status==403)
        login(employee,secret)
        # Grant removal is controlled by the test administrator through ORM on the disposable copy.
        snippet = """from pathlib import Path
assert Path('/data/NAS_BUSINESS_COPY').is_file()
from backend.core.document_models import DocumentAccessRule
from django.contrib.auth import get_user_model
u=get_user_model().objects.get(pk=%d)
DocumentAccessRule.objects.create(user=u,occurrence_id='%s',actions=['search','copy','preview'],effect='deny',reason='隔离浏览器测试撤权',created_by=u)
""" % (f['employee'],f['occurrence'])
        subprocess.run(['ssh','-o','BatchMode=yes',NAS,'docker','exec','-i',os.environ['PARITY_WEB'],'python','manage.py','shell','--no-imports'],input=snippet,text=True,encoding='utf-8',check=True,capture_output=True)
        for scope,path in [('30',preview),('45',admission),('65',detail)]:
            check(scope+' revoked source request denied',goto(path).status==403)
        goto('/data/pending/')
        check('65 revoked items disappear','隔离浏览器准入申请已补正' not in page.locator('main').inner_text() and '隔离待处理 last-project-a.xlsx' not in page.locator('main').inner_text())
        screenshot('65-after-revocation')
'''
exec(compile(source[:start]+body+source[end:],str(base),'exec'),{'__file__':str(base),'__name__':'__main__'})
