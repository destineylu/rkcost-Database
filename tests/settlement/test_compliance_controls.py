import uuid,hashlib
from decimal import Decimal
from django.test import override_settings
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError,PermissionDenied
from backend.core.models import Evidence,PricePublication,SourceGrant,NativeExcelSource
from backend.settlement import controls,services as formal
from backend.analysis import indicators
from backend.pricing import contract_release as release
import tests.settlement.test_formal_business as fixture
from openpyxl import Workbook

@override_settings(BUSINESS_SIMULATION_ONLY=True)
class ComplianceControlTests(fixture.FormalBusinessTests):
    def permission(self,person,code):person.user_permissions.add(Permission.objects.get(codename=code))

    def test_formal_suggestion_adoption_reuses_publication_and_preserves_bill(self):
        self.publish()
        from backend.quotation import services as quotes
        from backend.analysis.quotation import adopt
        quote=quotes.create(self.owner,'模拟正式建议替换验证')
        quotes.manual_add(self.owner,quote.pk,1,name='本次不同清单名称',specification='本次原始清单特征',unit='台',quantity='3.5',unit_price='1',discipline='other',notes='原清单备注')
        quote.refresh_from_db();line=quote.lines.first();pub=PricePublication.objects.first()
        adopt(self.owner,quote.pk,line_id=line.pk,selection='FORMAL:'+str(pub.pk),version=quote.version,token=str(uuid.uuid4()),ack=True)
        line.refresh_from_db();self.assertEqual(line.origin,'history');self.assertEqual(line.pdf_reference_id,pub.price_id)
        self.assertEqual(line.quantity,'3.5');self.assertEqual(line.reference_snapshot['name'],'本次不同清单名称')
        self.assertEqual(line.reference_snapshot['specification'],'本次原始清单特征')

    def test_site_same_original_location_cannot_mint_another_quantity(self):
        from zipfile import ZipFile
        path=self.root/'simulation-site.docx'
        with ZipFile(path,'w') as z:
            z.writestr('[Content_Types].xml','<Types/>')
            z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>SIMULATION 10 units</w:t></w:r></w:p></w:body></w:document>')
        params={'path':path,'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'locator':{'kind':'body','block':'p:1'},'quantity':'10','unit':'台','name':'模拟现场计量','reason':'模拟原始Word明确计量记录，不是业务签署确认','grant_user_ids':[u.pk for u in self.users.values()]}
        proof=controls.register_site(self.owner,self.agreement,**params)
        self.assertEqual(controls.register_site(self.owner,self.agreement,**params).pk,proof.pk)
        with self.assertRaises(ValidationError):controls.register_site(self.owner,self.agreement,**{**params,'quantity':'11'})
        with self.assertRaises(ValidationError):controls.register_site(self.owner,self.agreement,**{**params,'locator':{'kind':'body','block':'p:99'}})

    def measurement(self):
        from backend.settlement.import_work import preview_workbook
        wb=Workbook();ws=wb.active;ws.title='明确总量';ws.append(['项目名称','规格型号','单位','工程量']);ws.append(['模拟总量','明确分段','台',10])
        path=self.root/'total-quantity.xlsx';wb.save(path)
        return Evidence.objects.get(pk=preview_workbook(self.owner,self.agreement,path,hashlib.sha256(path.read_bytes()).hexdigest(),[u.pk for u in self.users.values()])[0]['measurement_evidence_id'])

    def plan(self,proof):return controls.propose_allocation(self.owner,self.agreement,evidence_id=proof.pk,parts=[{'label':'模拟A段','quantity':'3.5'},{'label':'模拟B段','quantity':'6.5'}],scope='模拟已确认按现场两个施工段明确计量',reason='模拟原计量总量对应两段且数量明确')

    def test_allocation_requires_exact_total_and_independent_confirmation(self):
        proof=self.measurement()
        with self.assertRaises(ValidationError):controls.propose_allocation(self.owner,self.agreement,evidence_id=proof.pk,parts=[{'label':'A','quantity':'3'},{'label':'B','quantity':'6'}],scope='模拟分配规则明确来源于原件',reason='模拟无效分配不能少于或多于原量')
        plan=self.plan(proof)
        with self.assertRaises(PermissionDenied):controls.decide(self.owner,plan,action='confirmed',reason='模拟不得由填报人自行确认工程量分配',token=uuid.uuid4())
        token=uuid.uuid4();controls.decide(self.users['quantity'],plan,action='confirmed',reason='模拟独立确认两段工程量与总量相符',token=token)
        controls.decide(self.users['quantity'],plan,action='confirmed',reason='模拟独立确认两段工程量与总量相符',token=token)
        children=list(Evidence.objects.filter(raw_observation__allocation_id=str(plan.pk)))
        self.assertEqual(len(children),2)
        formal.check_measurement(children[0],children[0].raw_observation['fields']['quantity'],'台','equipment','台')
        with self.assertRaises(ValidationError):formal.check_measurement(proof,'10','台','equipment','台')

    def test_parallel_pending_allocations_cannot_both_be_confirmed(self):
        proof=self.measurement();one=self.plan(proof);two=self.plan(proof)
        controls.decide(self.users['quantity'],one,action='confirmed',reason='模拟独立确认第一份唯一计量分配计划',token=uuid.uuid4())
        with self.assertRaises(ValidationError):controls.decide(self.users['quantity'],two,action='confirmed',reason='模拟重复确认总量分配应被阻止',token=uuid.uuid4())

    def test_allocation_part_cannot_be_settled_twice(self):
        self.publish();rule=self.approved_rule();proof=self.measurement();plan=self.plan(proof)
        controls.decide(self.users['quantity'],plan,action='confirmed',reason='模拟分配独立确认全部工程量与证据',token=uuid.uuid4())
        child=Evidence.objects.filter(raw_observation__allocation_id=str(plan.pk)).first();pub=PricePublication.objects.first()
        line={'publication_id':str(pub.pk),'quantity':child.raw_observation['fields']['quantity'],'unit':'台','name':'模拟A段','specification':'模拟明确特征','measurement_evidence_id':str(child.pk),'category':'other'}
        work=formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='SIM-ALLOCATION-A',project_name='模拟分段施工项目',work_date='2026-10-25',lines=[line],reason='模拟分配后引用唯一工程量分量',idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):formal.create_work_order(self.owner,self.agreement.pk,rule.pk,key='SIM-ALLOCATION-DUPLICATE',project_name='模拟重复工单',work_date='2026-10-25',lines=[line],reason='模拟不得重复计价已采用分量',idempotency_key=uuid.uuid4())
        with self.assertRaises(ValidationError):controls.decide(self.users['quantity'],plan,action='revoked',reason='模拟已有有效工单不能直接撤销工程量分配',token=uuid.uuid4())

    def approved(self):
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='模拟核算原结算全部明确金额',idempotency_key=uuid.uuid4())
        formal.decide_settlement(self.users['reviewer'],draft.pk,action='reviewed',reason='模拟独立复核结算全部清单与金额',snapshot_hash=draft.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='calculated')
        formal.decide_settlement(self.users['approver'],draft.pk,action='approved',reason='模拟独立审批冻结本版本结算数据',snapshot_hash=draft.snapshot['snapshot_sha256'],idempotency_key=uuid.uuid4(),expected_state='reviewed')
        return draft

    def prepare(self,draft):
        self.permission(self.owner,'prepare_cost_indicator')
        row=draft.snapshot['rows'][0]
        return indicators.prepare(self.owner,draft.pk,denominator=row['quantity'],unit=row['unit'],denominator_evidence_id=row['measurement_evidence_id'],scope='模拟本次全部维护工程按指定计量量为分母，非全楼单方成本',category='模拟维护',building='A座',project_type='模拟办公',reason='模拟经批准结算与明确计量分母生成候选')

    def test_indicator_rejects_unapproved_and_guessed_denominator(self):
        self.permission(self.owner,'prepare_cost_indicator')
        work=self.checked_work();draft=formal.calculate(self.owner,work.pk,reason='模拟待核算结算尚无业务批准',idempotency_key=uuid.uuid4());row=draft.snapshot['rows'][0]
        with self.assertRaises(ValidationError):indicators.prepare(self.owner,draft.pk,denominator='1000',unit='㎡',denominator_evidence_id=row['measurement_evidence_id'],scope='模拟不能随意填入建筑面积分母',category='维护',building='A座',project_type='办公',reason='模拟未批准记录不能形成指标')

    def test_indicator_independent_scope_confirmation_and_revocation(self):
        draft=self.approved();candidate=self.prepare(draft)
        self.permission(self.owner,'confirm_cost_indicator');self.permission(self.first,'confirm_cost_indicator')
        with self.assertRaises(ValidationError):indicators.decide(self.owner,candidate.pk,action='confirmed',scope='模拟不得自行确认指标适用范围',reason='模拟同人编制与确认必须阻止',token=uuid.uuid4())
        indicators.decide(self.first,candidate.pk,action='confirmed',scope='模拟仅供同范围维护项目参考，不适用于整栋楼造价',reason='模拟独立核对分子分母及适用范围',token=uuid.uuid4())
        self.assertEqual(indicators.accessible(self.owner)[0]['state'],'confirmed')
        self.assertEqual(indicators.accessible(self.owner,confirmed_only=True),[])
        indicators.decide(self.first,candidate.pk,action='revoked',scope='模拟原指标范围撤销不得继续使用',reason='模拟检查撤销后不再进入引用列表',token=uuid.uuid4())
        self.assertEqual(indicators.accessible(self.owner)[0]['state'],'revoked')

    def test_version_window_preserves_old_price_approval_and_date_limits(self):
        work=self.work();old=self.agreement
        newpath=self.root/'new-supplement.xlsx';wb=Workbook();ws=wb.active;ws.title='补充条款';ws.append(['模拟补充协议：明确保留旧版本历史工单适用期']);wb.save(newpath)
        sha=hashlib.sha256(newpath.read_bytes()).hexdigest()
        source=NativeExcelSource.objects.create(source_key=sha,relative_path=newpath.name,original_root=str(self.root),source_sha256=sha,size_bytes=newpath.stat().st_size,document_stage_candidate='SUPPLEMENT',project_group_candidate='模拟',business_directory='模拟',building_hint='A',parser_version='SIMULATION',parsing_state='PARSED',findings={'simulation':True})
        from backend.suppliers.models import SupplierQuoteSource
        SupplierQuoteSource.objects.create(contract=self.ledger,supplier=self.ledger.supplier,excel_source_id='NATIVE:'+str(source.pk),confirmation_state='confirmed')
        current=release.create_contract_authority(self.owner,self.ledger,source,name='模拟补充版本',scope='模拟维护补充协议明确历史适用条款',validity_from='2026-01-01',validity_to='2027-12-31',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='按验收合格的实际工程量计量',framework=True,reason='模拟新补充协议独立依据明确旧版适用期',primary_path=str(newpath),primary_sha=sha,primary_locator={'kind':'excel','worksheet':'补充条款','cell_range':'A1:A1'},grant_user_ids=[u.pk for u in self.users.values()],expected_version=old.pk)
        pub=PricePublication.objects.first()
        self.assertFalse(release.usable_publication(self.owner,pub,settlement=True,work_date=work.work_date))
        proposal=controls.propose_window(self.owner,current,old_contract_id=old.pk,publication_ids=list(PricePublication.objects.filter(price__line__contract=old).values_list('pk',flat=True)),date_from='2026-10-01',date_to='2026-10-31',evidence_id=current.primary_evidence_id,scope='模拟补充协议保留十月份旧版维护工程计价范围',reason='模拟依据补充协议明确历史日期窗口')
        controls.decide(self.first,proposal,action='confirmed',reason='模拟独立核对两个版本与补充适用日期',token=uuid.uuid4())
        self.assertTrue(release.usable_publication(self.owner,pub,settlement=True,work_date=work.work_date))
        self.assertFalse(release.usable_publication(self.owner,pub,settlement=True,work_date='2026-11-01'))
        self.assertFalse(release.usable_publication(self.owner,pub))
        formal.transition_work(self.owner,work.pk,action='submitted',reason='模拟按明确版本窗口提交十月份历史工单',idempotency_key=uuid.uuid4(),expected_state='draft')
        formal.transition_work(self.users['quantity'],work.pk,action='quantity_accepted',reason='模拟独立核量并检查版本适用范围',idempotency_key=uuid.uuid4(),expected_state='submitted')
        draft=formal.calculate(self.owner,work.pk,reason='模拟以旧版本已批准单价核算有效窗口工单',idempotency_key=uuid.uuid4())
        self.assertEqual(draft.snapshot['total'],'270.86')

for _name in list(fixture.FormalBusinessTests.__dict__):
    if _name.startswith('test_') and _name not in ComplianceControlTests.__dict__:setattr(ComplianceControlTests,_name,None)

