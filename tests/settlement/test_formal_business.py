"""Simulation-only role-based approval tests; never touch the real Registry."""
import tempfile,uuid,hashlib,json
from pathlib import Path
from decimal import Decimal
from django.test import TestCase,override_settings,Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError,PermissionDenied
from backend.core.models import (NativeExcelSource,NativeExcelPriceCandidate,ContractVersion,PricePublication,PriceRevision,ReviewDecision,
    SourceGrant,BusinessAction,RuleVersion,WorkOrder,SettlementDraft,SettlementLine,AuditEvent)
from backend.suppliers.models import BusinessMasterCandidate,Supplier,SupplierContract,SupplierAccess
from backend.suppliers import master_data
from backend.core.validation import canonical_digest
from backend.pricing import contract_release as release
from backend.settlement import services as formal
from backend.quotation import services as quotes
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import Workbook

@override_settings(WORKBENCH_MODE='registry',PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class FormalBusinessTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.settings_override=override_settings(WORKBENCH_ROOT=self.root);self.settings_override.enable();self.addCleanup(self.settings_override.disable)
        self.users={}
        roles={'owner':['suppliers.review_business_master','core.confirm_contract_authority','core.manage_business_sources','core.add_catalogchange','core.confirm_catalog_link','core.add_pricedraftrevision','core.confirm_framework_terms','core.submit_work_order'],
            'first':['core.add_reviewdecision','core.confirm_framework_terms'],'second':['core.add_reviewdecision'],'publisher':['core.publish_price'],
            'quantity':['core.review_work_quantity'],'reviewer':['core.review_settlement'],'approver':['core.approve_settlement']}
        for name,perms in roles.items():
            user=get_user_model().objects.create_user('simulation-'+name,password='synthetic-only-pass')
            for code in perms+['core.view_business_settlement','suppliers.view_supplier','core.view_nativeexcelpricecandidate','core.view_nativeexcelpartialpriceevidence','core.view_excelpriceintake','core.view_machinepriceintake']:
                app,codename=code.split('.');user.user_permissions.add(Permission.objects.get(content_type__app_label=app,codename=codename))
            self.users[name]=user
        self.owner=self.users['owner'];self.first=self.users['first'];self.second=self.users['second'];self.publisher=self.users['publisher']
        wb=Workbook();ws=wb.active;ws.title='清单';ws.append(['项目名称','规格型号','单位','工程量','单价','合价']);ws.append(['模拟风机','合成规格一','台',3.25,12.34,40.11]);ws.append(['模拟阀门','合成规格二','台',5,100,500])
        self.path=self.root/'模拟协议清单.xlsx';wb.save(self.path);sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.source=NativeExcelSource.objects.create(source_key=sha,relative_path=self.path.name,original_root=str(self.root),source_sha256=sha,size_bytes=self.path.stat().st_size,
            document_stage_candidate='CONTRACT_ATTACHMENT',project_group_candidate='模拟工程',business_directory='模拟',building_hint='A',parser_version='SIMULATION',parsing_state='PARSED',findings={'simulation':True})
        self.rows=[]
        for n,name,qty,rate,amount in [(2,'模拟风机','3.25','12.34','40.11'),(3,'模拟阀门','5','100','500')]:
            self.rows.append(NativeExcelPriceCandidate.objects.create(source=self.source,worksheet='清单',source_row=n,table_header_row=1,item_name=name,specification='合成规格',unit='台',quantity_raw=qty,unit_price_raw=rate,amount_raw=amount,recomputed_amount=amount,amount_check='MONEY_MATCH',source_columns={'name':1,'unit':3,'qty':4,'rate':5,'amount':6},price_stage_candidate='CONTRACT_ATTACHMENT',row_fingerprint=str(n)*64))
        payload={'sources':[{'path':str(self.path),'sha256':sha,'native_id':str(self.source.pk)}],'supplier_names':[]}
        self.candidate=BusinessMasterCandidate.objects.create(kind='contract',title='模拟业务资料包',source_key='a'*64,payload=payload,snapshot_sha256=canonical_digest(payload))
        decision=master_data.decide(self.owner,self.candidate.pk,outcome='confirmed',data={'supplier_name':'模拟业务工程有限公司','evidence_reference':'模拟签署文件清单及第1行附件依据','evidence_path':str(self.path),'contract_number':'SIMULATION-C1','project_name':'模拟业务项目','title':'模拟框架协议','signed_date':'2026-01-01','amount':'100000'},reason='模拟业务流程验收，非真实合同确权',expected_decision='',idempotency_key=uuid.uuid4())
        self.ledger=decision.contract
        self.agreement=release.create_contract_authority(self.owner,self.ledger,self.source,name='模拟框架协议',scope='模拟协议约定的风机及阀门维护工程',validity_from='2026-01-01',validity_to='2027-12-31',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='按验收合格的实际工程量计量',framework=True,
            reason='模拟业务授权确认，所有数据仅供程序验收',primary_path=str(self.path),primary_sha=sha,primary_locator={'kind':'excel','worksheet':'清单','cell_range':'A1:F3'},grant_user_ids=[u.pk for u in self.users.values()])

    def submit(self):return release.submit_native(self.owner,self.agreement.pk,self.source.pk,member_ids=[r.pk for r in self.rows],stage='framework_quote_attachment',business_date='2026-01-01',reason='模拟清单来源及价格口径已经逐项核对',idempotency_key=uuid.uuid4(),checked=True)

    def publish(self):
        batch=self.submit()
        for user,slot in [(self.first,'review_1'),(self.second,'review_2')]:release.review_native(user,batch.pk,slot=slot,outcome='accept',reason='模拟独立审核：对照原件完整核对批次清单',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        release.publish_native(self.publisher,batch.pk,use_scope='仅模拟业务框架协议结算及历史参考使用',allow_settlement=True,reason='模拟第三人独立发布审核一致的清单',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        return batch

    def confirm(self, user=None, batch=None):
        batch = batch or self.submit()
        release.confirm_native(user or self.publisher, batch.pk, use_scope='模拟框架协议结算', allow_settlement=True, reason='已核对原件',
                               snapshot_hash=batch.snapshot_sha256, idempotency_key=uuid.uuid4())
        return batch

    def test_one_person_other_than_the_submitter_confirms_and_publishes(self):
        batch = self.confirm()
        publications = list(PricePublication.objects.all())
        self.assertEqual(len(publications), len(self.rows))
        pub = publications[0]
        self.assertIsNone(pub.review_2_id)
        self.assertEqual((pub.approver_id, pub.review_1.reviewer_id), (self.publisher.pk, self.publisher.pk))
        self.assertEqual(pub.approved_scope['confirmation'], 'single')
        self.assertTrue(release.usable_publication(self.owner, pub, settlement=True))
        from backend.core.models import AuditEvent
        event = AuditEvent.objects.get(operation='business.prices.confirm', entity_id=batch.pk)
        self.assertEqual(event.actor_id, self.publisher.pk)
        self.assertEqual(event.payload['submitted_by'], str(self.owner.pk))

    def test_the_submitter_cannot_confirm_their_own_batch(self):
        self.owner.user_permissions.add(Permission.objects.get(codename='publish_price'))
        self.owner = get_user_model().objects.get(pk=self.owner.pk)
        batch = self.submit()
        with self.assertRaises(ValidationError):
            self.confirm(self.owner, batch)
        self.assertFalse(PricePublication.objects.exists())

    def test_confirming_needs_the_publish_permission(self):
        with self.assertRaises((ValidationError, PermissionDenied)):
            self.confirm(self.second)
        self.assertFalse(PricePublication.objects.exists())

    def test_a_returned_batch_cannot_then_be_confirmed(self):
        batch = self.submit()
        release.review_native(self.first, batch.pk, slot='review_1', outcome='reject',
                              reason='合同金额与原件不符，需核对', snapshot_hash=batch.snapshot_sha256, idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):
            self.confirm(batch=batch)

    def test_a_single_confirmation_without_its_marker_is_invalid(self):
        self.confirm()
        pub = PricePublication.objects.first()
        pub.approved_scope = {**pub.approved_scope, 'confirmation': ''}
        with self.assertRaises(ValidationError):
            pub.full_clean(validate_unique=False)

    def test_the_batch_page_confirms_in_one_step(self):
        batch = self.submit()
        client = Client(); client.force_login(self.publisher)
        page = client.get(f'/business/price-batches/{batch.pk}/').content.decode()
        self.assertIn('确认并发布', page)
        self.assertNotIn('第二人独立审核', page)
        response = client.post(f'/business/price-batches/{batch.pk}/', {'action': 'confirm', 'use_scope': '模拟协议结算', 'allow_settlement': 'yes', 'reason': '已核对原件',
                                                                        'checked': 'yes', 'snapshot_hash': batch.snapshot_sha256, 'request_key': str(uuid.uuid4())})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PricePublication.objects.count(), len(self.rows))
        from backend.workbench.review_queue import batch_queue
        self.assertEqual(batch_queue(self.publisher, [self.agreement], ''), [])

    def approved_rule(self):
        proposed=formal.propose_rule(self.owner,self.agreement.pk,tax_mode='add',tax_rate='6',measurement_basis='按验收合格的实际工程量计量',rounding='ROUND_HALF_UP',rate_factor='1',fixed_adjustment='0',scope='模拟协议约定的风机及阀门维护工程',evidence_id=self.agreement.primary_evidence_id,reason='模拟约定逐行四舍五入，未税另计6%，系数1无另调',idempotency_key=uuid.uuid4())
        return formal.approve_rule(self.first,proposed.pk,reason='模拟业务独立确认全部计价规则及依据',idempotency_key=uuid.uuid4())

    def work(self):
        self.publish();rule=self.approved_rule();publications=list(PricePublication.objects.order_by('price__line__source_line_key'))
        wb=Workbook();ws=wb.active;ws.title='实际计量';ws.append(['项目名称','规格型号','单位','工程量'])
        for pub in publications:ws.append([pub.price.name_raw,'模拟实际施工规格','台','4.5' if pub.price.unit_price_raw=='12.34' else '2'])
        path=self.root/'actual-measurements.xlsx';wb.save(path)
        from backend.settlement.import_work import preview_workbook
        measured=preview_workbook(self.owner,self.agreement,path,hashlib.sha256(path.read_bytes()).hexdigest(),[u.pk for u in self.users.values()])
        lines=[]
        for pub in publications:
            qty='4.5' if pub.price.unit_price_raw=='12.34' else '2'
            observation=next(r for r in measured if r['name']==pub.price.name_raw)
            lines.append({'publication_id':str(pub.pk),'quantity':qty,'name':pub.price.name_raw,'specification':'模拟实际施工规格','unit':'台','measurement_evidence_id':observation['measurement_evidence_id'],'upload_evidence':observation['upload_evidence'],'category':'hvac'})
        return formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='SIMULATION-W1',project_name='模拟风机维护项目',work_date='2026-10-25',lines=lines,reason='模拟现场工程量记录及验收附件已经登记',idempotency_key=uuid.uuid4(),simulated_business=True)

    def checked_work(self):
        work=self.work();formal.transition_work(self.owner,work.pk,action='submitted',reason='模拟填报人提交实际工程量及证据',idempotency_key=uuid.uuid4(),expected_state='draft')
        formal.transition_work(self.users['quantity'],work.pk,action='quantity_accepted',reason='模拟现场独立核查工程量与附件一致',idempotency_key=uuid.uuid4(),expected_state='submitted');return work

    def test_candidates_cannot_automatically_confirm_or_overwrite(self):
        self.assertEqual(Supplier.objects.count(),1);self.assertEqual(PricePublication.objects.count(),0)
        self.assertRaises(ValidationError,self.candidate.save)
        outsider=get_user_model().objects.create_user('outsider')
        with self.assertRaises(PermissionDenied):master_data.require(outsider)
        with self.assertRaises(ValidationError):master_data.decide(self.owner,self.candidate.pk,outcome='confirmed',data={},reason='拒绝重复确认已经处理的候选',expected_decision='',idempotency_key=uuid.uuid4())

    def test_native_submission_uses_original_double_review_and_publication(self):
        batch=self.submit();self.assertEqual(PricePublication.objects.count(),0)
        release.review_native(self.first,batch.pk,slot='review_1',outcome='accept',reason='模拟首次独立核对原件与金额通过',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):release.review_native(self.first,batch.pk,slot='review_2',outcome='accept',reason='同一人不得进行第二次独立审核',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        release.review_native(self.second,batch.pk,slot='review_2',outcome='accept',reason='模拟另一人员独立核对原件通过',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        token=uuid.uuid4()
        for _ in range(2):release.publish_native(self.publisher,batch.pk,use_scope='模拟验收协议结算与历史价格参考用途',allow_settlement=True,reason='模拟发布人依据两名审核一致意见发布',snapshot_hash=batch.snapshot_sha256,idempotency_key=token)
        self.assertEqual(PricePublication.objects.count(),2);self.assertEqual(ReviewDecision.objects.count(),4)
        self.assertEqual(len(release.confirmed_native_prices(self.owner)['records']),2)
        self.rows[0].refresh_from_db();self.assertEqual(self.rows[0].review_state,'EXTRACTED_UNREVIEWED')

    def test_unapproved_or_unauthorized_prices_cannot_enter_formal_quote(self):
        batch=self.submit();quote=quotes.create(self.owner,'模拟正式价格引用')
        price=PriceRevision.objects.first()
        with self.assertRaises(Exception):quotes.reference(self.owner,quote.pk,'FORMAL:'+str(price.pk),1)
        self.assertEqual(quote.lines.count(),0)

    def test_formal_quote_reuses_original_models_and_frozen_price(self):
        self.publish();quote=quotes.create(self.owner,'模拟正式单价报价');pub=PricePublication.objects.filter(price__unit_price_raw='12.34').first()
        line=quotes.reference(self.owner,quote.pk,'FORMAL:'+str(pub.price_id),1);line.refresh_from_db();self.assertEqual(line.pdf_reference_id,pub.price_id)
        quotes.edit(self.owner,quote.pk,2,{str(line.pk):{'quantity':'4.5','discipline':'hvac'}})
        self.assertEqual(quotes.summary(quote)['total'],'55.53');self.assertFalse(quotes.summary(quote)['rows'][0]['historical_changed'])

    def test_rule_requires_independent_confirmation(self):
        draft=formal.propose_rule(self.owner,self.agreement.pk,tax_mode='add',tax_rate='6',measurement_basis='按验收合格的实际工程量计量',rounding='ROUND_HALF_UP',rate_factor='1',fixed_adjustment='0',scope='模拟现场约定工程范围和计量对象',evidence_id=self.agreement.primary_evidence_id,reason='模拟业务规则完整提议及附件依据',idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):formal.approve_rule(self.owner,draft.pk,reason='同一人不得批准本人提议的规则',idempotency_key=uuid.uuid4())

    def test_full_work_quantity_calculation_review_approval_and_immutable_archive(self):
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='根据已确认工程量与协议规则进行模拟核算',idempotency_key=uuid.uuid4())
        self.assertEqual(draft.snapshot['net'],'255.53');self.assertEqual(draft.snapshot['tax'],'15.33');self.assertEqual(draft.snapshot['total'],'270.86')
        self.owner.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='review_settlement'))
        with self.assertRaises(ValidationError):formal.decide_settlement(self.owner,draft.pk,action='reviewed',reason='本人不得复核本人编制结算金额',snapshot_hash=draft.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='calculated')
        formal.decide_settlement(self.users['reviewer'],draft.pk,action='reviewed',reason='模拟独立复核单价工程量规则及汇总金额',snapshot_hash=draft.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='calculated')
        formal.decide_settlement(self.users['approver'],draft.pk,action='approved',reason='模拟第四人结算审批与冻结归档确认',snapshot_hash=draft.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='reviewed')
        self.assertEqual(formal.state('settlement',draft.pk),'approved');self.assertEqual(draft.settlementline_set.count(),2)
        self.assertEqual(formal.ledger_summary(self.owner)['total'],'0.00')
        draft.total_value=Decimal('1');self.assertRaises(ValidationError,draft.save)

    def test_quantity_reviewer_independent_and_no_calculation_before_check(self):
        work=self.work()
        with self.assertRaises(ValidationError):formal.calculate(self.owner,work.pk,reason='尚未核量不能直接计算正式结算',idempotency_key=uuid.uuid4())
        formal.transition_work(self.owner,work.pk,action='submitted',reason='模拟工程量已经填报并提交审核',idempotency_key=uuid.uuid4(),expected_state='draft')
        with self.assertRaises(PermissionDenied):formal.transition_work(self.owner,work.pk,action='quantity_accepted',reason='同一人尝试绕过工程量独立审核',idempotency_key=uuid.uuid4(),expected_state='submitted')

    def test_revoked_grants_fail_closed_and_legacy_amount_guard_remains(self):
        self.publish();pub=PricePublication.objects.first();self.assertTrue(release.usable_publication(self.owner,pub,settlement=True))
        SourceGrant.objects.filter(user=self.owner,occurrence=pub.price.primary_evidence.occurrence).update(can_review=False,revoked_at=__import__('django').utils.timezone.now())
        self.assertFalse(release.usable_publication(self.owner,pub,settlement=True))

    def test_rejected_batch_needs_new_price_revision_and_cannot_publish(self):
        batch=self.submit();release.review_native(self.first,batch.pk,slot='review_1',outcome='needs_evidence',reason='模拟发现签署附件口径需要补充资料',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):release.publish_native(self.publisher,batch.pk,use_scope='模拟没有双人通过不得正式发布价格',allow_settlement=True,reason='尝试缺少独立审核的发布必须被拒绝',snapshot_hash=batch.snapshot_sha256,idempotency_key=uuid.uuid4())
        self.assertEqual(PricePublication.objects.count(),0)
        newer=self.submit();self.assertNotEqual(batch.pk,newer.pk);self.assertEqual(PriceRevision.objects.filter(revision=2).count(),2)
        with self.assertRaises(ValidationError):release.checked_prices(batch,self.first)

    def test_prices_derived_from_unknown_units_or_amount_mismatch_are_blocked(self):
        NativeExcelPriceCandidate.objects.filter(pk=self.rows[0].pk).update(amount_raw='999')
        with self.assertRaises(ValidationError):self.submit()
        self.assertEqual(PriceRevision.objects.count(),0)

    def test_published_snapshot_tampering_and_revoked_reviewer_fail_closed(self):
        self.publish();pub=PricePublication.objects.first();self.assertTrue(release.usable_publication(self.owner,pub))
        PriceRevision.objects.filter(pk=pub.price_id).update(unit_price_raw='7',unit_price_value=Decimal('7'));pub.price.refresh_from_db()
        self.assertFalse(release.usable_publication(self.owner,pub))

    def test_unit_mismatch_date_and_missing_measurement_proof_cannot_create_work(self):
        self.publish();rule=self.approved_rule();pub=PricePublication.objects.first()
        row={'publication_id':str(pub.pk),'quantity':'2','name':'模拟施工','specification':'规格','unit':'m2','measurement_evidence_id':str(self.agreement.primary_evidence_id),'category':'hvac'}
        with self.assertRaises(ValidationError):formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='BAD-WORK',project_name='模拟',work_date='2026-10-25',lines=[row],reason='拒绝单位不符的工单，不能自动换算',idempotency_key=uuid.uuid4())
        row['unit']='台'
        with self.assertRaises(ValidationError):formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='BAD-WORK',project_name='模拟',work_date='2030-01-01',lines=[row],reason='拒绝超过协议有效期间的实际施工日期',idempotency_key=uuid.uuid4())
        self.assertEqual(WorkOrder.objects.count(),0)

    def test_upload_preserves_sequence_specification_and_raw_row_evidence(self):
        self.publish();rule=self.approved_rule();wb=Workbook();ws=wb.active;ws.title='工程量';ws.append(['项目名称','规格型号','单位','工程量']);ws.append(['模拟风机','上传规格一','台',4.5]);ws.append(['模拟阀门','上传规格二','台',2]);path=self.root/'work-upload.xlsx';wb.save(path)
        from backend.settlement.import_work import preview_workbook
        sha=hashlib.sha256(path.read_bytes()).hexdigest();rows=preview_workbook(self.owner,self.agreement,path,sha,[u.pk for u in self.users.values()])
        self.assertEqual([r['name'] for r in rows],['模拟风机','模拟阀门']);self.assertEqual(rows[1]['specification'],'上传规格二');self.assertEqual(rows[1]['upload_evidence']['row'],3)

    def test_approved_settlement_correction_keeps_original_and_supersedes_only_after_new_approval(self):
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='模拟核算首次工程量并提交结算',idempotency_key=uuid.uuid4())
        def approve(d):
            formal.decide_settlement(self.users['reviewer'],d.pk,action='reviewed',reason='模拟结算复核人独立核对全部项目',snapshot_hash=d.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='calculated')
            formal.decide_settlement(self.users['approver'],d.pk,action='approved',reason='模拟结算审批人独立批准冻结版本',snapshot_hash=d.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='reviewed')
        approve(draft);original=copy_snapshot=json.loads(json.dumps(draft.snapshot))
        lines=[{**r,'quantity':'5' if r['unit_price']=='12.34' else r['quantity']} for r in work.source_snapshot['lines']]
        wb=Workbook();ws=wb.active;ws.title='更正计量';ws.append(['项目名称','规格型号','单位','工程量'])
        for row in lines:ws.append([row['name'],row['specification'],row['unit'],row['quantity']])
        path=self.root/'corrected-measurement.xlsx';wb.save(path)
        from backend.settlement.import_work import preview_workbook
        observed=preview_workbook(self.owner,self.agreement,path,hashlib.sha256(path.read_bytes()).hexdigest(),[u.pk for u in self.users.values()])
        for row in lines:
            proof=next(r for r in observed if r['name']==row['name']);row['measurement_evidence_id']=proof['measurement_evidence_id'];row['upload_evidence']=proof['upload_evidence']
        newer=formal.create_work_order(self.owner,self.agreement.pk,work.source_snapshot['rule_id'],key=work.key,project_name='模拟工程量有依据更正',work_date=work.work_date.isoformat(),lines=lines,reason='模拟根据补充现场证据更正工单，保留原批准版本',idempotency_key=uuid.uuid4(),supersedes_id=str(work.pk),simulated_business=True)
        self.assertEqual(formal.state('settlement',draft.pk),'approved')
        formal.transition_work(self.owner,newer.pk,action='submitted',reason='模拟提交有依据的更正工单工程量',idempotency_key=uuid.uuid4(),expected_state='draft')
        formal.transition_work(self.users['quantity'],newer.pk,action='quantity_accepted',reason='模拟独立核量审核本次更正工程量',idempotency_key=uuid.uuid4(),expected_state='submitted')
        replacement=formal.calculate(self.owner,newer.pk,reason='模拟依据复核工程量计算更正结算',idempotency_key=uuid.uuid4());approve(replacement)
        draft.refresh_from_db();self.assertEqual(draft.snapshot,original);self.assertEqual(formal.state('settlement',draft.pk),'superseded');self.assertEqual(formal.state('settlement',replacement.pk),'approved')

    def test_legacy_incomplete_drafts_cannot_bypass_amount_guard(self):
        work=self.checked_work()
        with self.assertRaises(ValidationError):SettlementDraft.objects.create(work_order=work,revision=1,snapshot={'untrusted':'fake'},total_value=Decimal('5'))
        self.assertEqual(SettlementDraft.objects.count(),0)

    def test_role_source_scopes_and_browser_routes_are_enforced(self):
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='模拟准备页面及来源授权回归检查',idempotency_key=uuid.uuid4())
        self.client.force_login(self.owner)
        for route in ['/business/master-data/',f'/business/master-data/{self.candidate.pk}/',f'/business/contracts/{self.agreement.pk}/',f'/business/work-orders/{work.pk}/',f'/business/settlements/{draft.pk}/','/framework/']:
            response=self.client.get(route);self.assertEqual(response.status_code,200,route)
        other=get_user_model().objects.create_user('supplier-outsider')
        other.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='view_business_settlement'))
        self.client.force_login(other);self.assertEqual(self.client.get(f'/business/settlements/{draft.pk}/').status_code,404)
        self.assertEqual(self.client.get('/business/master-data/').status_code,403)
        anonymous=Client();self.assertEqual(anonymous.get(f'/business/settlements/{draft.pk}/').status_code,302)

    def test_settlement_excel_status_evidence_and_amount_are_exact(self):
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='模拟验证未批准结算导出不得冒充批准文件',idempotency_key=uuid.uuid4())
        from backend.settlement.export import export_settlement
        from openpyxl import load_workbook as read_book
        import io
        wb=read_book(io.BytesIO(export_settlement(draft)));ws=wb['工单结算书']
        values={row[0].value:row[9].value for row in ws if len(row)>9}
        self.assertEqual(values['结算总额'],270.86);self.assertIn('模拟业务流程验收',ws['B2'].value);self.assertIn('来源与工程量依据',wb.sheetnames)

    def test_ai_boundary_never_sends_confidential_data(self):
        from backend.pricing.ai_assistance import AssistanceRequest,local_suggestions,RemoteModelBoundary
        result=local_suggestions(AssistanceRequest('请查询风机维护台数'))
        self.assertFalse(result['remote_called']);self.assertFalse(result['price_approved'])
        with self.assertRaises(PermissionError):RemoteModelBoundary().infer(AssistanceRequest('保密合同'))

    def test_explicit_existing_contract_link_and_supplement_do_not_duplicate_master(self):
        from backend.suppliers.models import ContractAdjustment
        for kind,number,amount in [('existing','SIMULATION-C1','100000'),('adjustment','SIMULATION-C1-S1','-500')]:
            payload=self.candidate.payload;candidate=BusinessMasterCandidate.objects.create(kind='contract',title='模拟额外资料包',source_key=canonical_digest({'kind':kind}),payload=payload,snapshot_sha256=canonical_digest(payload))
            data={'record_kind':kind,'existing_contract_id':str(self.ledger.pk),'same_contract_confirmed':'yes','parent_contract_id':str(self.ledger.pk),
                'supplier_id':str(self.ledger.supplier_id),'supplier_name':self.ledger.supplier.name,'evidence_reference':'模拟同一原合同或补充协议签署依据','evidence_path':str(self.path),'contract_number':number,'signed_date':'2026-01-01','amount':amount}
            decision=master_data.decide(self.owner,candidate.pk,outcome='confirmed',data=data,reason='模拟明确关联原合同及补充协议增减，不自动归并',expected_decision='',idempotency_key=uuid.uuid4())
            self.assertEqual(decision.contract_id,self.ledger.pk)
        self.assertEqual(Supplier.objects.count(),1);self.assertEqual(SupplierContract.objects.count(),1);self.assertEqual(ContractAdjustment.objects.get().amount_delta,Decimal('-500'))

    def test_work_post_uses_raw_state_and_is_simulation_forced_in_test_mode(self):
        work=self.work();self.client.force_login(self.owner)
        response=self.client.get(f'/business/work-orders/{work.pk}/');self.assertContains(response,'name="expected_state" value="draft"')
        response=self.client.post(f'/business/work-orders/{work.pk}/',{'action':'submitted','reason':'模拟通过真实网页表单提交工程量审核','request_key':str(uuid.uuid4()),'expected_state':'draft'})
        self.assertEqual(response.status_code,302);self.assertEqual(formal.state('work_order',work.pk),'submitted')

    def test_multi_work_order_upload_metadata_and_atomic_creation(self):
        self.publish();rule=self.approved_rule();pubs=list(PricePublication.objects.all());wb=Workbook();ws=wb.active;ws.title='工单批次';ws.append(['工单编号','工程项目','工作日期','项目名称','规格型号','单位','工程量','协议单价编号'])
        for index,pub in enumerate(pubs,1):ws.append([f'BATCH-W{index}','模拟批次项目','2026-10-25',pub.price.name_raw,'原始规格','台',2,str(pub.pk)])
        path=self.root/'batch-work.xlsx';wb.save(path);sha=hashlib.sha256(path.read_bytes()).hexdigest()
        from backend.settlement.import_work import preview_workbook
        rows=preview_workbook(self.owner,self.agreement,path,sha,[u.pk for u in self.users.values()]);self.assertEqual([r['work_key'] for r in rows],['BATCH-W1','BATCH-W2'])
        self.client.force_login(self.owner);session=self.client.session;session['business_work_previews']={'batch':{'contract_id':str(self.agreement.pk),'rows':rows}};session.save()
        data={'action':'create','preview_key':'batch','rule_id':str(rule.pk),'request_key':str(uuid.uuid4()),'checked':'yes','reason':'模拟导入两个工单，检查原始分组与事务一致性','simulated_business':'yes'}
        for index,row in enumerate(rows,1):data.update({f'publication_{index}':row['publication_id'],f'name_{index}':row['name'],f'specification_{index}':row['specification'],f'unit_{index}':row['unit'],f'quantity_{index}':row['quantity'],f'category_{index}':'hvac'})
        response=self.client.post(f'/business/contracts/{self.agreement.pk}/work-orders/new/',data)
        self.assertEqual(response.status_code,302);self.assertEqual(WorkOrder.objects.filter(key__startswith='BATCH-W').count(),2)

    def test_contract_quantity_is_not_measurement_and_duplicate_measurement_is_rejected(self):
        work=self.work();rule=RuleVersion.objects.get(pk=work.source_snapshot['rule_id']);lines=work.source_snapshot['lines']
        with self.assertRaises(ValidationError):formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='DUPLICATE-EVIDENCE',project_name='模拟重复计量',work_date='2026-10-25',lines=lines,reason='同一计量原件行不得同时由另一工单重复采用',idempotency_key=uuid.uuid4())
        pub=PricePublication.objects.first()
        with self.assertRaises(ValidationError):formal.check_measurement(self.agreement.primary_evidence,'2','台',pub.price.unit_id,pub.price.unit_raw)

    def test_agreement_suspend_resume_terminate_blocks_new_usage_without_erasing_archive(self):
        self.publish();pub=PricePublication.objects.first();self.assertTrue(release.usable_publication(self.owner,pub))
        formal.change_agreement_status(self.owner,self.agreement.pk,action='suspended',reason='模拟因业务资料补证暂时停止本协议办理',expected_state='active',idempotency_key=uuid.uuid4())
        self.assertFalse(release.usable_publication(self.owner,pub));self.assertEqual(PricePublication.objects.count(),2)
        formal.change_agreement_status(self.owner,self.agreement.pk,action='active',reason='模拟资料已经补齐，授权恢复本协议办理',expected_state='suspended',idempotency_key=uuid.uuid4())
        self.assertTrue(release.usable_publication(self.owner,pub))
        formal.change_agreement_status(self.owner,self.agreement.pk,action='terminated',reason='模拟依据终止协议文件结束本版本的办理',expected_state='active',idempotency_key=uuid.uuid4())
        self.assertFalse(release.usable_publication(self.owner,pub))
        with self.assertRaises(ValidationError):formal.change_agreement_status(self.owner,self.agreement.pk,action='active',reason='已终止版本不能无新依据原地重新生效',expected_state='terminated',idempotency_key=uuid.uuid4())


    def test_supplementary_rows_and_quantities_are_checked_in_one_pass(self):
        work = self.repair_work(with_extra=True)
        formal.transition_work(self.owner, work.pk, action='submitted', reason='填报人提交含协议外补充行的提报', idempotency_key=uuid.uuid4(), expected_state='draft')
        self.first.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='review_work_quantity'))
        formal.transition_work(self.first, work.pk, action='quantity_accepted', reason='一并核对补充行与工程量', idempotency_key=uuid.uuid4(), expected_state='submitted')
        self.assertEqual(formal.state('work_order', work.pk), 'quantity_accepted')
        self.assertEqual([a.action for a in formal.actions('work_order', work.pk)][-2:], ['supplement_approved', 'quantity_accepted'])
        draft = formal.calculate(self.owner, work.pk, reason='按规则核算含协议外补充的结算', idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):  # the person who checked the rows does not approve them
            self.first.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='approve_settlement'))
            formal.decide_settlement(self.first, draft.pk, action='approved', reason='审核人不得兼任审批', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        formal.decide_settlement(self.users['approver'], draft.pk, action='approved', reason='审批并冻结含协议外补充的结算', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        self.assertEqual(formal.state('settlement', draft.pk), 'approved')

    def test_a_calculated_settlement_is_approved_without_a_second_review(self):
        work = self.checked_work()
        draft = formal.calculate(self.owner, work.pk, reason='根据已确认工程量与协议规则进行核算', idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):  # the quantity checker does not approve what they checked
            self.users['quantity'].user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='approve_settlement'))
            formal.decide_settlement(self.users['quantity'], draft.pk, action='approved', reason='核量人不得审批', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        formal.decide_settlement(self.users['approver'], draft.pk, action='approved', reason='审批并冻结本次结算版本', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        self.assertEqual(formal.state('settlement', draft.pk), 'approved')

    def test_the_approver_can_send_a_settlement_back(self):
        work = self.checked_work()
        draft = formal.calculate(self.owner, work.pk, reason='根据已确认工程量与协议规则进行核算', idempotency_key=uuid.uuid4())
        formal.decide_settlement(self.users['approver'], draft.pk, action='returned', reason='税率口径与协议不符请补证', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        self.assertEqual(formal.state('settlement', draft.pk), 'returned')

    def test_self_review_and_skipped_steps_show_plain_chinese_refusal(self):
        work = self.checked_work()
        draft = formal.calculate(self.owner, work.pk, reason='根据已确认工程量与协议规则进行模拟核算', idempotency_key=uuid.uuid4())
        self.owner.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='review_settlement'),
                                        Permission.objects.get(content_type__app_label='core', codename='approve_settlement'))
        client = Client(); client.force_login(get_user_model().objects.get(pk=self.owner.pk))
        url = f'/business/settlements/{draft.pk}/'
        base = {'checked': 'yes', 'reason': '自审测试用依据文字', 'snapshot_hash': draft.snapshot['snapshot_sha256']}
        review = client.post(url, {**base, 'action': 'reviewed', 'expected_state': 'calculated', 'request_key': str(uuid.uuid4())})
        self.assertContains(review, '结算复核人需独立于填报人及工程量审核人', status_code=400)
        skipped = client.post(url, {**base, 'action': 'approved', 'expected_state': 'calculated', 'request_key': str(uuid.uuid4())})
        self.assertEqual(skipped.status_code, 400)
        self.assertEqual(formal.state('settlement', draft.pk), 'calculated')

    def test_home_hides_flagged_simulation_and_orders_todos_by_role(self):
        work = self.work()
        formal.transition_work(self.owner, work.pk, action='submitted', reason='模拟填报人提交实际工程量及证据', idempotency_key=uuid.uuid4(), expected_state='draft')
        checker = Client(); checker.force_login(get_user_model().objects.get(pk=self.users['quantity'].pk))
        default = checker.get('/')
        self.assertNotContains(default, '待独立核定工程量')
        self.assertContains(default, '查看模拟记录')
        self.assertContains(default, '导入清单报价')
        shown = checker.get('/?sim=1')
        self.assertContains(shown, '待独立核定工程量')
        self.assertContains(shown, '隐藏模拟记录')
        records = checker.get('/framework/simulation/')
        self.assertContains(records, work.key)
        hub = checker.get('/framework/')
        self.assertNotContains(hub, work.key)
        self.assertContains(hub, '下一步')
        self.assertContains(hub, '单价已发布')

    def test_home_for_account_without_business_rights_has_no_price_or_framework_entries(self):
        user = get_user_model().objects.create_user('plain-user', password='synthetic-only-pass')
        client = Client(); client.force_login(user)
        page = client.get('/')
        self.assertContains(page, '导入清单报价')
        self.assertNotContains(page, '快速查价')
        self.assertNotContains(page, '数据状态')
        self.assertEqual(client.get('/framework/').status_code, 403)


    # ---- repair report, auto numbering, supplementary lines, recommendation, summary ----
    def measured(self, rows, name='repair-measure.xlsx'):
        wb = Workbook(); ws = wb.active; ws.title = '维修提报'
        ws.append(['序号', '项目名称', '规格型号', '单位', '工程量'])
        for index, row in enumerate(rows, 1):
            ws.append([index, *row])
        path = self.root / name; wb.save(path)
        from backend.settlement.import_work import preview_workbook
        return preview_workbook(self.owner, self.agreement, path, hashlib.sha256(path.read_bytes()).hexdigest(), [u.pk for u in self.users.values()])

    def repair_work(self, key='', with_extra=False, repair=True, again=False):
        if again:
            rule = RuleVersion.objects.filter(state='approved').order_by('-version').first()
        else:
            self.publish(); rule = self.approved_rule()
        pubs = {p.price.name_raw: p for p in PricePublication.objects.all()}
        sheet = [('模拟风机', '合成规格一', '台', '4.5')]
        if with_extra:
            sheet.append(('协议外应急抢修', '现场确认', '项', '1'))
        observed = self.measured(sheet, name='repair-measure-2.xlsx' if again else 'repair-measure.xlsx')
        lines = [{'publication_id': str(pubs['模拟风机'].pk), 'quantity': '4.5', 'name': '模拟风机', 'specification': '合成规格一', 'unit': '台',
                  'measurement_evidence_id': observed[0]['measurement_evidence_id'], 'upload_evidence': observed[0]['upload_evidence'], 'category': 'hvac'}]
        extra = [{'name': '协议外应急抢修', 'specification': '现场确认', 'unit': '项', 'quantity': '1', 'unit_price': '300',
                  'reason': '协议无此项，参照现场报价单确认', 'measurement_evidence_id': observed[1]['measurement_evidence_id'],
                  'upload_evidence': observed[1]['upload_evidence'], 'category': 'other'}] if with_extra else None
        return formal.create_work_order(self.owner, self.agreement.pk, rule.pk, key=key, project_name='A座维修', work_date='2026-10-25', lines=lines,
            reason='维修提报单：A座3层卫生间维修', idempotency_key=uuid.uuid4(),
            repair={'building': 'A座', 'location': '3层卫生间', 'description': '风机故障更换', 'reporter': 'simulation-owner'} if repair else None, supplementary=extra)

    def test_repair_info_is_kept_and_numbers_are_assigned_without_reuse(self):
        first = self.repair_work()
        self.assertEqual(first.key, 'NO.001')
        self.assertEqual(first.source_snapshot['repair']['location'], '3层卫生间')
        formal.validate_work_order(first)
        self.assertEqual(formal.next_work_key(), 'NO.002')
        plain = self.repair_work(again=True, repair=False)
        self.assertEqual(plain.key, 'NO.002')
        self.assertNotIn('repair', plain.source_snapshot)
        self.assertNotIn('supplementary', plain.source_snapshot)

    def test_supplementary_lines_need_extra_independent_review_before_quantity_review(self):
        work = self.repair_work(with_extra=True)
        self.assertEqual(len(work.source_snapshot['supplementary']), 1)
        formal.transition_work(self.owner, work.pk, action='submitted', reason='填报人提交含协议外补充行的提报', idempotency_key=uuid.uuid4(), expected_state='draft')
        with self.assertRaises(ValidationError):  # quantity review cannot skip the extra review
            formal.transition_work(self.users['quantity'], work.pk, action='quantity_accepted', reason='直接核量不应允许', idempotency_key=uuid.uuid4(), expected_state='submitted')
        with self.assertRaises(ValidationError):  # the reporter cannot extra-review their own supplement
            self.owner.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='confirm_framework_terms'))
            formal.transition_work(self.owner, work.pk, action='supplement_approved', reason='本人不得额外审核', idempotency_key=uuid.uuid4(), expected_state='submitted')
        formal.transition_work(self.first, work.pk, action='supplement_approved', reason='独立核对协议无此项且报价有依据', idempotency_key=uuid.uuid4(), expected_state='submitted')
        self.assertEqual(formal.state('work_order', work.pk), 'supplement_approved')
        formal.transition_work(self.users['quantity'], work.pk, action='quantity_accepted', reason='独立核对工程量与附件一致', idempotency_key=uuid.uuid4(), expected_state='supplement_approved')
        draft = formal.calculate(self.owner, work.pk, reason='按规则核算含协议外补充的结算', idempotency_key=uuid.uuid4())
        flagged = [r for r in draft.snapshot['rows'] if r.get('supplementary')]
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]['amount'], '300.00')
        self.assertEqual(draft.snapshot['supplementary_total'], '300.00')
        self.assertEqual(draft.snapshot['net'], '355.53')  # 12.34 x 4.5 = 55.53 plus 300.00, supplement priced without the agreement factor
        self.assertIsNone(draft.settlementline_set.get(position=2).price_id)
        self.first.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='review_settlement'))
        with self.assertRaises(ValidationError):
            formal.decide_settlement(self.first, draft.pk, action='reviewed', reason='额外审核人不得复核结算', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        formal.decide_settlement(self.users['reviewer'], draft.pk, action='reviewed', reason='独立复核含协议外补充的结算', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        formal.decide_settlement(self.users['approver'], draft.pk, action='approved', reason='批准并冻结含协议外补充的结算', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='reviewed')
        from backend.settlement.export import export_settlement
        import io
        from openpyxl import load_workbook
        sheet = load_workbook(io.BytesIO(export_settlement(draft)))['工单结算书']
        text = ' '.join(str(c.value) for row in sheet.iter_rows() for c in row if c.value)
        self.assertIn('【协议外补充】协议外应急抢修', text)
        self.assertIn('3层卫生间', text)

    def test_work_without_supplement_does_not_need_extra_review(self):
        work = self.repair_work(repair=False)
        formal.transition_work(self.owner, work.pk, action='submitted', reason='填报人提交实际工程量及证据', idempotency_key=uuid.uuid4(), expected_state='draft')
        with self.assertRaises(ValidationError):
            formal.transition_work(self.first, work.pk, action='supplement_approved', reason='没有补充行不需要额外审核', idempotency_key=uuid.uuid4(), expected_state='submitted')
        formal.transition_work(self.users['quantity'], work.pk, action='quantity_accepted', reason='独立核对工程量与附件一致', idempotency_key=uuid.uuid4(), expected_state='submitted')

    def test_supplementary_line_needs_price_reason_and_matching_original(self):
        self.publish(); rule = self.approved_rule()
        observed = self.measured([('协议外应急抢修', '现场确认', '项', '1')])
        base = {'name': '协议外应急抢修', 'specification': '现场确认', 'unit': '项', 'quantity': '1', 'unit_price': '300', 'reason': '协议无此项，参照现场报价单',
                'measurement_evidence_id': observed[0]['measurement_evidence_id'], 'upload_evidence': observed[0]['upload_evidence'], 'category': 'other'}
        for change in ({'unit_price': '0'}, {'reason': '短'}, {'quantity': '2'}, {'unit': '台'}):
            with self.assertRaises(ValidationError):
                formal.create_work_order(self.owner, self.agreement.pk, rule.pk, key='', project_name='补充', work_date='2026-10-25', lines=[],
                    reason='维修提报单：只有补充行', idempotency_key=uuid.uuid4(), supplementary=[{**base, **change}])

    def test_recommendation_ranks_by_description_and_never_adopts(self):
        from backend.settlement.recommend import recommend
        self.publish()
        found = recommend(list(PricePublication.objects.select_related('price')), '大厅模拟风机不转，需要更换')
        self.assertEqual(found[0]['publication'].price.name_raw, '模拟风机')
        self.assertEqual(recommend(list(PricePublication.objects.select_related('price')), ''), [])

    def test_repair_form_creates_draft_with_original_sheet_and_flags_supplement(self):
        self.publish(); self.approved_rule()
        client = Client(); client.force_login(get_user_model().objects.get(pk=self.owner.pk))
        url = f'/business/contracts/{self.agreement.pk}/repair/new/'
        page = client.post(url, {'action': 'suggest', 'description': '大厅模拟风机不转，需要更换', 'work_date': '2026-10-25'})
        self.assertContains(page, '模拟风机')
        self.assertContains(page, '不会自动采用')
        pub = PricePublication.objects.filter(price__name_raw='模拟风机').first()
        created = client.post(url, {'action': 'create', 'checked': 'yes', 'description': '大厅模拟风机不转，需要更换', 'building': 'A座', 'location': '3层大厅',
            'work_date': '2026-10-25', 'work_key': '', 'request_key': str(uuid.uuid4()), f'qty_{pub.pk}': '4.5', 'x_name_1': '协议外应急抢修', 'x_unit_1': '项',
            'x_qty_1': '1', 'x_rate_1': '300', 'x_reason_1': '协议无此项，参照现场报价单确认', **self.role_fields(extra=True)})
        self.assertEqual(created.status_code, 302, created.content.decode()[:600])
        work = WorkOrder.objects.get(key='NO.001')
        self.assertEqual(work.source_snapshot['repair']['reporter'], 'simulation-owner')
        self.assertEqual(len(work.source_snapshot['lines']), 1)
        self.assertEqual(len(work.source_snapshot['supplementary']), 1)
        detail = client.get(created['Location'])
        self.assertContains(detail, '协议外补充')
        self.assertContains(detail, '3层大厅')
        missing = client.post(url, {'action': 'create', 'checked': 'yes', 'description': '', 'work_date': '2026-10-25', 'request_key': str(uuid.uuid4())})
        self.assertEqual(missing.status_code, 400)
        self.assertContains(missing, '请填写维修描述', status_code=400)

    def test_summary_by_agreement_and_home_extra_review_todo(self):
        work = self.repair_work(with_extra=True)
        formal.transition_work(self.owner, work.pk, action='submitted', reason='填报人提交含协议外补充行的提报', idempotency_key=uuid.uuid4(), expected_state='draft')
        reviewer = Client(); reviewer.force_login(get_user_model().objects.get(pk=self.first.pk))
        self.assertContains(reviewer.get('/'), '含协议外补充行，待额外审核')
        summary = reviewer.get('/framework/summary/')
        self.assertContains(summary, '按协议汇总')
        self.assertContains(summary, '模拟框架协议')
        self.assertContains(summary, 'NO.001')
        self.assertContains(summary, '含协议外补充')
        outsider = Client(); outsider.force_login(get_user_model().objects.create_user('no-rights', password='synthetic-only-pass'))
        self.assertEqual(outsider.get('/framework/summary/').status_code, 403)

    def test_repair_original_keeps_whole_submission_and_pages_label_supplement_price(self):
        self.publish(); self.approved_rule()
        client = Client(); client.force_login(get_user_model().objects.get(pk=self.owner.pk))
        pub = PricePublication.objects.filter(price__name_raw='模拟风机').first()
        created = client.post(f'/business/contracts/{self.agreement.pk}/repair/new/', {'action': 'create', 'checked': 'yes', 'description': '大厅模拟风机不转，需要更换', 'building': 'A座',
            'location': '3层大厅', 'work_date': '2026-10-25', 'work_key': '', 'request_key': str(uuid.uuid4()), f'qty_{pub.pk}': '4.5', 'x_name_1': '协议外应急抢修',
            'x_unit_1': '项', 'x_qty_1': '1', 'x_rate_1': '300', 'x_reason_1': '协议无此项，参照现场报价单确认', **self.role_fields(extra=True)})
        self.assertEqual(created.status_code, 302)
        work = WorkOrder.objects.get(key='NO.001')
        from openpyxl import load_workbook
        sheets = load_workbook(sorted((self.root / 'formal-work-uploads').glob('*.xlsx'))[-1])
        info = {r[0]: r[1] for r in sheets['提报信息'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(info['维修描述'], '大厅模拟风机不转，需要更换')
        self.assertEqual(info['提报人'], 'simulation-owner')
        extras = list(sheets['协议外补充'].iter_rows(min_row=2, values_only=True))
        self.assertEqual(extras[0][0], '协议外应急抢修')
        self.assertEqual(str(extras[0][1]), '300')
        self.assertIn('现场报价单', extras[0][2])
        detail = client.get(created['Location'])
        self.assertContains(detail, '协议外补充审核')
        formal.transition_work(self.owner, work.pk, action='submitted', reason='填报人提交含协议外补充行的提报', idempotency_key=uuid.uuid4(), expected_state='draft')
        self.assertContains(client.get(created['Location']), '待协议外补充额外审核')
        evidence_id = work.source_snapshot['supplementary'][0]['measurement_evidence_id']
        page = client.get(f'/evidence/{evidence_id}/')
        self.assertContains(page, 'NO.001 维修提报')
        self.assertContains(page, '人工报价，非协议单价')
        self.assertContains(page, '协议无此项，参照现场报价单确认')

    # ---- save consistency, numbering at save, role-based source grants ----
    def role_fields(self, extra=False):
        fields = {'grant_quantity': str(self.users['quantity'].pk), 'grant_review': str(self.users['reviewer'].pk), 'grant_approve': str(self.users['approver'].pk)}
        return {**fields, 'grant_extra': str(self.first.pk)} if extra else fields

    def repair_post(self, client, **extra):
        pub = PricePublication.objects.filter(price__name_raw='模拟风机').first()
        data = {'action': 'create', 'checked': 'yes', 'description': '大厅模拟风机不转，需要更换', 'building': 'A座', 'location': '3层大厅', 'work_date': '2026-10-25',
                'request_key': str(uuid.uuid4()), f'qty_{pub.pk}': '4.5', **self.role_fields()}
        data.update(extra)
        return client.post(f'/business/contracts/{self.agreement.pk}/repair/new/', data)

    def repair_client(self):
        self.publish(); self.approved_rule()
        client = Client(); client.force_login(get_user_model().objects.get(pk=self.owner.pk))
        return client

    def leftovers(self):
        from backend.core.models import SourceOccurrence, SourceGrant, Evidence
        return (WorkOrder.objects.count(), SourceOccurrence.objects.count(), SourceGrant.objects.count(), Evidence.objects.count(),
                sorted(p.name for p in (self.root / 'formal-work-uploads').glob('*')) if (self.root / 'formal-work-uploads').exists() else [],
                sorted(p.name for p in (self.root / 'evidence' / 'objects').rglob('*') if p.is_file()), AuditEvent.objects.count())

    def test_failed_repair_save_leaves_no_records_or_files_and_uses_no_number(self):
        from unittest import mock
        client = self.repair_client(); before = self.leftovers()
        with mock.patch('backend.settlement.services.create_work_order', side_effect=ValidationError('模拟保存失败')):
            page = self.repair_post(client)
        self.assertContains(page, '模拟保存失败', status_code=400)
        self.assertEqual(self.leftovers(), before)
        self.assertEqual(formal.next_work_key(), 'NO.001')

    def test_repair_save_retries_lock_contention_then_reports_chinese_failure(self):
        from unittest import mock
        from django.db import OperationalError
        from backend.workbench import repair_views
        client = self.repair_client(); real = repair_views._save_once
        calls = []

        def flaky(*args):
            calls.append(1)
            if len(calls) < 3:
                raise OperationalError('database is locked')
            return real(*args)
        with mock.patch.object(repair_views, '_save_once', side_effect=flaky), mock.patch.object(repair_views.time, 'sleep'):
            self.assertEqual(self.repair_post(client).status_code, 302)
        self.assertEqual(len(calls), 3)
        before = self.leftovers()
        with mock.patch.object(repair_views, '_save_once', side_effect=OperationalError('database is locked')) as always, mock.patch.object(repair_views.time, 'sleep'), self.assertLogs('backend.workbench.repair', level='ERROR'):
            page = self.repair_post(client)
        self.assertEqual(always.call_count, 4)
        self.assertContains(page, '系统正忙，本次提报未保存', status_code=400)
        self.assertContains(page, '错误编号', status_code=400)
        self.assertContains(page, '大厅模拟风机不转', status_code=400)  # what was typed is kept
        self.assertEqual(self.leftovers(), before)

    def test_repeated_submit_of_one_form_creates_one_work_order(self):
        client = self.repair_client(); key = str(uuid.uuid4())
        first = self.repair_post(client, request_key=key); second = self.repair_post(client, request_key=key)
        self.assertEqual(first['Location'], second['Location'])
        self.assertEqual(WorkOrder.objects.count(), 1)

    def test_source_grants_follow_chosen_roles_only(self):
        from backend.core.models import SourceGrant, Evidence
        client = self.repair_client()
        extra_person = get_user_model().objects.create_user('second-checker', password='synthetic-only-pass')
        extra_person.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='review_work_quantity'), Permission.objects.get(content_type__app_label='core', codename='view_business_settlement'))
        SourceGrant.objects.create(occurrence=self.agreement.primary_evidence.occurrence, user=extra_person, can_review=True)
        form = client.get(f'/business/contracts/{self.agreement.pk}/repair/new/')
        self.assertContains(form, 'second-checker')
        self.assertNotContains(form, 'name="grant_users"')
        self.assertNotContains(form, 'name="work_key"')
        self.assertContains(self.repair_post(client, grant_quantity=''), '请选择工程量核查人', status_code=400)
        extra_person.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='approve_settlement'))
        same = self.repair_post(client, grant_quantity=str(extra_person.pk), grant_approve=str(extra_person.pk))
        self.assertContains(same, '结算批准人须独立于工程量核查人及协议外补充审核人', status_code=400)
        self.assertEqual(WorkOrder.objects.count(), 0)
        ok = self.repair_post(client, grant_quantity=str(extra_person.pk))
        self.assertEqual(ok.status_code, 302)
        work = WorkOrder.objects.get()
        occurrence = Evidence.objects.get(pk=work.source_snapshot['lines'][0]['measurement_evidence_id']).occurrence
        people = set(SourceGrant.objects.filter(occurrence=occurrence).values_list('user__username', flat=True))
        self.assertEqual(people, {'simulation-owner', 'second-checker', 'simulation-approver'})

    def test_simulation_page_offers_simulated_todos_entry(self):
        client = Client(); client.force_login(get_user_model().objects.get(pk=self.owner.pk))
        self.assertContains(client.get('/framework/simulation/'), '查看模拟待办')
        self.assertNotContains(client.get('/'), '查看模拟待办')

    def test_blank_role_is_refused_even_with_one_candidate_and_stays_blank(self):
        client = self.repair_client()
        form = client.get(f'/business/contracts/{self.agreement.pk}/repair/new/').content.decode()
        self.assertIn(f'<option value="{self.users["quantity"].pk}" selected', form)  # only candidate is shown as chosen
        self.assertNotIn(f'<option value="{self.first.pk}" selected', form)  # the conditional role is never chosen for you
        extra = {'x_name_1': '协议外应急抢修', 'x_unit_1': '项', 'x_qty_1': '1', 'x_rate_1': '300', 'x_reason_1': '协议无此项，参照现场报价单确认'}
        page = self.repair_post(client, **extra)
        self.assertContains(page, '请选择协议外补充额外审核人', status_code=400)
        blank = self.repair_post(client, grant_approve='')
        self.assertContains(blank, '请选择结算批准人', status_code=400)
        self.assertNotIn(f'<option value="{self.users["approver"].pk}" selected', blank.content.decode())  # emptied choice is not refilled
        self.assertEqual(WorkOrder.objects.count(), 0)
        self.assertEqual(self.repair_post(client, grant_extra=str(self.first.pk), **extra).status_code, 302)

    def minimal_filer(self):
        from backend.core.models import SourceGrant
        user = get_user_model().objects.create_user('minimal-filer', password='synthetic-only-pass')
        for code in ('submit_work_order', 'view_business_settlement'):
            user.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename=code))
        SourceGrant.objects.create(occurrence=self.agreement.primary_evidence.occurrence, user=user, can_review=False)
        return get_user_model().objects.get(pk=user.pk)

    def test_minimal_filer_saves_report_and_review_flow_still_works(self):
        from backend.core.models import SourceGrant, Evidence, DocumentLinkRevision, CatalogChange
        self.publish(); self.approved_rule()
        filer = self.minimal_filer()
        client = Client(); client.force_login(filer)
        page = self.repair_post(client)
        self.assertEqual(page.status_code, 302)
        work = WorkOrder.objects.get(key='NO.001')
        self.assertEqual(work.owner_id, filer.pk)
        self.assertEqual(work.source_snapshot['repair']['reporter'], 'minimal-filer')
        occurrence = Evidence.objects.get(pk=work.source_snapshot['lines'][0]['measurement_evidence_id']).occurrence
        link = DocumentLinkRevision.objects.get(occurrence=occurrence)
        self.assertEqual(link.contract_id, self.agreement.pk)
        self.assertTrue(link.reasoning['automatic_attachment'])
        self.assertEqual(link.reasoning['work_key'], 'NO.001')
        change = CatalogChange.objects.get(pk=link.change_id)
        self.assertEqual(change.actor_id, filer.pk)
        self.assertIn('系统自动登记维修提报附件', change.reason)
        self.assertTrue(AuditEvent.objects.get(entity_id=change.pk).payload['automatic_attachment'])
        self.assertFalse(SourceGrant.objects.get(user=filer, occurrence=self.agreement.primary_evidence.occurrence).can_review)
        self.assertEqual(set(SourceGrant.objects.filter(occurrence=occurrence).values_list('user__username', flat=True)),
                         {'minimal-filer', 'simulation-quantity', 'simulation-approver'})
        formal.transition_work(filer, work.pk, action='submitted', reason='最小权限填报人提交工程量', idempotency_key=uuid.uuid4(), expected_state='draft')
        formal.transition_work(self.users['quantity'], work.pk, action='quantity_accepted', reason='独立核对工程量与附件一致', idempotency_key=uuid.uuid4(), expected_state='submitted')
        draft = formal.calculate(filer, work.pk, reason='按规则核算最小权限提报', idempotency_key=uuid.uuid4())
        formal.decide_settlement(self.users['approver'], draft.pk, action='approved', reason='批准并冻结本次结算版本', snapshot_hash=draft.snapshot['snapshot_sha256'], idempotency_key=uuid.uuid4(), expected_state='calculated')
        self.assertEqual(formal.state('settlement', draft.pk), 'approved')

    def test_minimal_filer_keeps_no_general_source_or_catalog_rights(self):
        from backend.pricing.contract_release import verified_source
        from backend.catalog.linking import change_links
        from backend.ingestion.storage import IngestionError
        self.publish(); self.approved_rule()
        filer = self.minimal_filer()
        with self.assertRaises(PermissionDenied):
            verified_source(self.path, self.source.source_sha256, filer)
        with self.assertRaises(IngestionError):
            change_links(entries=[{'occurrence_id': str(self.agreement.primary_evidence.occurrence_id), 'expected_revision_id': None, 'cluster_id': None, 'contract_id': None,
                                   'relation_kind': 'boq_detail', 'state': 'confirmed', 'evidence_ids': [], 'reasoning': {}}], actor=filer, operation='confirm', reason='越权确认', idempotency_key=uuid.uuid4())
        with self.assertRaises(PermissionDenied):
            release.check_contract(filer, self.agreement)  # review-level use of the agreement stays refused

    def test_attachment_registration_only_accepts_this_report_and_valid_people(self):
        from django.db import transaction
        from backend.settlement.import_work import register_repair_attachment
        self.publish(); self.approved_rule()
        filer = self.minimal_filer()
        stray = self.root / 'not-a-report.xlsx'
        wb = Workbook(); wb.active.append(['项目名称', '规格型号', '单位', '工程量']); wb.active.append(['模拟风机', '规格', '台', 1]); wb.save(stray)
        sha = hashlib.sha256(stray.read_bytes()).hexdigest()
        with self.assertRaises(ValidationError):  # outside the transaction
            register_repair_attachment(filer, self.agreement, stray, sha, work_key='NO.001', grant_user_ids=[])
        with transaction.atomic():
            with self.assertRaises(ValidationError):  # not a file generated for a report
                register_repair_attachment(filer, self.agreement, stray, sha, work_key='NO.001', grant_user_ids=[])
        directory = self.root / 'formal-work-uploads'; directory.mkdir(exist_ok=True)
        target = directory / (sha + '.xlsx'); target.write_bytes(stray.read_bytes())
        plain = get_user_model().objects.create_user('no-role', password='synthetic-only-pass')
        with self.assertRaises(ValidationError), transaction.atomic():
            register_repair_attachment(filer, self.agreement, target, sha, work_key='NO.001', grant_user_ids=[plain.pk])
        checker_out = get_user_model().objects.create_user('role-no-access', password='synthetic-only-pass')
        checker_out.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='review_work_quantity'), Permission.objects.get(content_type__app_label='core', codename='view_business_settlement'))
        with self.assertRaises(ValidationError), transaction.atomic():
            register_repair_attachment(filer, self.agreement, target, sha, work_key='NO.001', grant_user_ids=[checker_out.pk])
        outsider = get_user_model().objects.create_user('no-submit', password='synthetic-only-pass')
        with self.assertRaises(PermissionDenied), transaction.atomic():
            register_repair_attachment(outsider, self.agreement, target, sha, work_key='NO.001', grant_user_ids=[])
        with transaction.atomic():
            first = register_repair_attachment(filer, self.agreement, target, sha, work_key='NO.001', grant_user_ids=[self.users['quantity'].pk])
        self.assertTrue(first)
        from backend.ingestion.storage import IngestionError
        with self.assertRaises(IngestionError), transaction.atomic():  # a linked source cannot be attached again
            register_repair_attachment(filer, self.agreement, target, sha, work_key='NO.002', grant_user_ids=[])

    def test_minimal_filer_failed_save_rolls_back_and_outsiders_are_refused(self):
        from unittest import mock
        self.publish(); self.approved_rule()
        filer = self.minimal_filer()
        client = Client(); client.force_login(filer); before = self.leftovers()
        with mock.patch('backend.settlement.services.create_work_order', side_effect=ValidationError('模拟保存失败')):
            self.assertContains(self.repair_post(client), '模拟保存失败', status_code=400)
        self.assertEqual(self.leftovers(), before)
        no_access = get_user_model().objects.create_user('no-access', password='synthetic-only-pass')
        no_access.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='submit_work_order'))
        other = Client(); other.force_login(no_access)
        self.assertEqual(self.repair_post(other).status_code, 404)
        read_only = get_user_model().objects.create_user('read-only', password='synthetic-only-pass')
        read_only.user_permissions.add(Permission.objects.get(content_type__app_label='core', codename='view_business_settlement'))
        from backend.core.models import SourceGrant
        SourceGrant.objects.create(occurrence=self.agreement.primary_evidence.occurrence, user=read_only, can_review=False)
        third = Client(); third.force_login(read_only)
        self.assertEqual(self.repair_post(third).status_code, 403)
        self.assertEqual(WorkOrder.objects.count(), 0)

    def test_user_visible_errors_are_chinese_and_codes_stay_in_the_log(self):
        from backend.ingestion.storage import IngestionError
        from backend.workbench.business_views import issue_text
        with self.assertLogs('backend.workbench.business', level='WARNING') as logged:
            text = issue_text(IngestionError('catalog_unavailable'))
            other = issue_text(IngestionError('some_new_internal_code'))
            parsed = issue_text(ValueError('badly formed hexadecimal UUID string'))
        self.assertNotIn('catalog_unavailable', text)
        self.assertIn('原件归属确认未完成', text)
        self.assertNotIn('some_new_internal_code', other)
        self.assertIn('错误编号', other)
        self.assertNotIn('UUID', parsed)
        self.assertIn('catalog_unavailable', ' '.join(logged.output))
        self.assertIn('some_new_internal_code', ' '.join(logged.output))
        self.assertEqual(issue_text(ValueError('清单表头需要核对')), '清单表头需要核对')

    def test_general_confirmation_cannot_claim_the_attachment_exemption(self):
        from backend.catalog.linking import change_links
        from backend.ingestion.storage import IngestionError
        self.publish(); self.approved_rule()
        filer = self.minimal_filer()
        occurrence = self.agreement.primary_evidence
        with self.assertRaises(IngestionError):
            change_links(entries=[{'occurrence_id': str(occurrence.occurrence_id), 'expected_revision_id': None, 'cluster_id': str(self.agreement.cluster_id), 'contract_id': str(self.agreement.pk),
                                   'relation_kind': 'boq_detail', 'state': 'confirmed', 'evidence_ids': [str(occurrence.pk)], 'reasoning': {'blockers': [], 'resolutions': {}, 'automatic_attachment': True}}],
                         actor=filer, operation='confirm', reason='伪造自动登记标记', idempotency_key=uuid.uuid4())
