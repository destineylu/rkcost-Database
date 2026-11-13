"""供应商管理制度 V2.0：业务规则、审批、权限、历史记录和页面。只用测试内建立的数据。"""
import io
import uuid
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import SimpleTestCase, TestCase, override_settings

from backend.suppliers import ai, ledger, lifecycle, policy
from backend.suppliers.models import (ContractPerformance, Rectification, Supplier, SupplierAdmission, SupplierApproval, SupplierApprovalStep,
                                      SupplierCategory, SupplierChangeLog, SupplierContract, SupplierEvaluation, SupplierLicense, SupplierProfile,
                                      SupplierProject, SupplierQualification, SupplierStatusChange)

User = get_user_model()


def full_marks(table, level='excellent'):
    return {r['code']: ({'value': '100'} if r['quant'] else {'level': level}) | {'evidence': '验收单编号 YS-01'} for r in policy.indicator_rows(table)}


class ScoringTests(SimpleTestCase):
    def test_full_marks_are_seventy_plus_thirty(self):
        for table in policy.SPECIAL:
            result = policy.score_evaluation(table, full_marks(table))
            self.assertEqual((result['general'], result['special'], result['total'], result['grade'], result['errors']),
                             (Decimal('70.0'), Decimal('30.0'), Decimal('100.0'), 'A', []), table)

    def test_five_levels_and_one_decimal(self):
        inputs = full_marks('4.2')
        inputs['G01']['level'] = 'good'      # 12 × 85% = 10.2
        inputs['S2']['level'] = 'improve'    # 8 × 50% = 4.0
        result = policy.score_evaluation('4.2', inputs)
        self.assertEqual(result['total'], Decimal('94.2'))
        self.assertEqual(next(r for r in result['rows'] if r['code'] == 'G01')['score'], Decimal('10.2'))

    def test_quantitative_tables(self):
        inputs = full_marks('4.3')
        inputs['S1']['value'], inputs['S2']['value'] = '96', '86'   # 表3 → 4.9；表4 → 4.9
        rows = {r['code']: r['score'] for r in policy.score_evaluation('4.3', inputs)['rows']}
        self.assertEqual((rows['S1'], rows['S2']), (Decimal('4.9'), Decimal('4.9')))
        inputs = full_marks('4.1')
        inputs['S2']['value'] = '97.5'      # 表2 → 6.8
        self.assertEqual({r['code']: r['score'] for r in policy.score_evaluation('4.1', inputs)['rows']}['S2'], Decimal('6.8'))

    def test_not_applicable_is_redistributed_never_full_marks(self):
        inputs = full_marks('4.5')
        inputs['S4'] = {'na': True, 'evidence': ''}
        result = policy.score_evaluation('4.5', inputs)
        self.assertTrue(any('重新分配理由' in e for e in result['errors']))
        result = policy.score_evaluation('4.5', inputs, redistribution_reason='本次活动无突发处置环节，负责人确认')
        self.assertEqual(result['errors'], [])
        self.assertEqual(sum(r['max'] for r in result['rows'] if r['group'] == 'special'), Decimal('30'))
        self.assertEqual(result['special'], Decimal('30.0'))
        inputs['G05'] = {'na': True, 'evidence': 'x'}
        self.assertTrue(any('通用指标' in e for e in policy.score_evaluation('4.5', inputs, redistribution_reason='确认理由说明')['errors']))

    def test_evidence_is_required_and_double_deductions_are_caught(self):
        inputs = full_marks('4.2')
        inputs['G03']['evidence'] = ''
        self.assertTrue(any('成果稳定性' in e for e in policy.score_evaluation('4.2', inputs)['errors']))
        inputs = full_marks('4.2')
        inputs['G01'].update(level='pass', issue='吊顶返工')
        inputs['S2'].update(level='pass', issue='吊顶返工')
        result = policy.score_evaluation('4.2', inputs)
        self.assertEqual(result['repeated'], ['吊顶返工'])
        self.assertTrue(result['errors'])
        self.assertFalse(policy.score_evaluation('4.2', inputs, duplicate_note='返工影响验收，另造成工序失控')['errors'])

    def test_design_accuracy_is_capped_after_a_major_error(self):
        inputs = full_marks('4.4')
        inputs['S1']['major_error'] = True
        self.assertEqual({r['code']: r['score'] for r in policy.score_evaluation('4.4', inputs)['rows']}['S1'], Decimal('4.0'))


class AnnualRatingTests(SimpleTestCase):
    def ev(self, n, score, settlement=None, **extra):
        return {'id': str(n), 'contract': f'C{n}', 'score': Decimal(score), 'settlement': settlement, 'workload': None, **extra}

    def test_single_contract_uses_its_score(self):
        result = policy.annual_rating([self.ev(1, '88.5', None)])
        self.assertEqual((result['method'], result['score'], result['grade']), ('single', Decimal('88.50'), 'B'))

    def test_amount_weighting_caps_one_contract_at_half(self):
        weights = policy.capped_weights([Decimal(800), Decimal(100), Decimal(100)])
        self.assertEqual([round(w, 4) for w in weights], [Decimal('0.5'), Decimal('0.25'), Decimal('0.25')])
        self.assertEqual([round(w, 4) for w in policy.capped_weights([Decimal(900), Decimal(100)])], [Decimal('0.5'), Decimal('0.5')])
        result = policy.annual_rating([self.ev(1, '95', 800), self.ev(2, '80', 100), self.ev(3, '70', 100)])
        self.assertEqual((result['method'], result['score']), ('amount', Decimal('85.00')))

    def test_caps_and_missing_data(self):
        result = policy.annual_rating([self.ev(1, '98', 500), self.ev(2, '55', 100)])
        self.assertEqual(result['grade'], 'C')   # 加权 90.83，但有单次低于60分
        invitations = [{'effective': True, 'responded': False, 'reasonable_refusal': False}] * 3 + [{'effective': True, 'responded': True, 'reasonable_refusal': False}] \
            + [{'effective': True, 'responded': False, 'reasonable_refusal': True}]
        result = policy.annual_rating([self.ev(1, '95')], invitations=invitations)
        self.assertEqual((result['response_rate'], result['grade']), ('25.00', 'B'))
        self.assertEqual(policy.annual_rating([])['grade'], 'N')
        self.assertTrue(policy.annual_rating([self.ev(1, '90', None), self.ev(2, '80', 100)])['errors'])
        self.assertEqual(policy.annual_rating([self.ev(1, '90'), self.ev(2, '80')], method='equal')['score'], Decimal('85.00'))

    def test_reminders_and_dormancy(self):
        today = date(2026, 11, 5)
        key = SupplierLicense(is_key=True, expires_on=today + timedelta(days=55))
        self.assertEqual(policy.license_reminder(key, today)['stage'], '到期前60日内')
        self.assertIsNone(policy.license_reminder(SupplierLicense(is_key=False, expires_on=today + timedelta(days=55)), today))
        self.assertEqual(policy.license_reminder(SupplierLicense(is_key=True, expires_on=today - timedelta(days=1)), today)['level'], 'expired')
        self.assertEqual(policy.working_days_after(date(2026, 11, 6), 5), date(2026, 11, 13))


@override_settings(WORKBENCH_MODE='registry')
class LifecycleTests(TestCase):
    def setUp(self):
        perms = lambda *names: [Permission.objects.get(codename=n) for n in names]
        self.initiator = User.objects.create_user('dept-staff', password='x')
        self.initiator.user_permissions.add(*perms('view_supplier', 'initiate_supplier_matters', 'evaluate_supplier'))
        self.manager = User.objects.create_user('supplier-admin', password='x')
        self.manager.user_permissions.add(*perms('view_supplier', 'manage_supplier_records', 'evaluate_supplier'))
        self.approver = User.objects.create_user('vp', password='x')
        self.approver.user_permissions.add(*perms('view_supplier'))
        group = Group.objects.create(name='分管副总（测试）')
        self.approver.groups.add(group)
        for matter in ('admission', 'exception', 'qualification', 'rating', 'status', 'appeal'):
            SupplierApprovalStep.objects.create(matter=matter, order=1, label='分管副总审批', group=group, authority_reference='测试授权')
        self.category = SupplierCategory.objects.get(code='03-01')

    def admission(self, **extra):
        extra.setdefault('unified_credit_code', '91110000TEST00001X')
        item = SupplierAdmission.objects.create(name='北京测试装饰工程有限公司', created_by=self.initiator,
                                                basic={'service_area': '北京'}, risk_level='high', conclusion='trial',
                                                prequal={k: {'result': 'pass', 'evidence': '原件核对'} for k, _, _ in lifecycle.PREQUAL_ITEMS},
                                                verification={'method': 'site', 'team': '甲,乙,丙'}, exception={'type': 'none'}, **extra)
        item.categories.add(self.category)
        return item

    def approve(self, approval):
        lifecycle.act(self.manager, approval.pk, 'approve', '复核登记')
        return lifecycle.act(self.approver, approval.pk, 'approve', '同意')

    def test_catalogue_has_the_eighteen_categories(self):
        self.assertEqual(SupplierCategory.objects.count(), 18)
        self.assertEqual((self.category.default_risk, self.category.evaluation_table), ('high', '4.2'))
        self.assertEqual(SupplierCategory.objects.get(code='05-02').default_risk, 'low')

    def test_no_chain_means_no_submission(self):
        SupplierApprovalStep.objects.filter(matter='status').delete()
        supplier = Supplier.objects.create(supplier_code='S1', name='甲公司')
        q = SupplierQualification.objects.create(supplier=supplier, category=self.category, risk_level='high', status='effective')
        with self.assertRaisesMessage(ValidationError, '尚未按公司授权配置'):
            lifecycle.request_status(self.initiator, supplier, [str(q.pk)], 'suspend', '质量事故调查中，暂停新增合作')

    def test_admission_review_approval_and_separation(self):
        item = self.admission()
        approval = lifecycle.submit_admission(self.initiator, item.pk)
        with self.assertRaises(PermissionDenied):
            lifecycle.act(self.initiator, approval.pk, 'approve', '自己批')
        with self.assertRaises(PermissionDenied):
            lifecycle.act(self.approver, approval.pk, 'approve', '跳过复核')
        lifecycle.act(self.manager, approval.pk, 'approve', '查重无重复，资料齐全')
        with self.assertRaises(PermissionDenied):
            lifecycle.act(self.manager, approval.pk, 'approve', '同一人再批')
        approval = lifecycle.act(self.approver, approval.pk, 'approve', '同意入库')
        self.assertEqual((approval.state, approval.applied), ('approved', True))
        supplier = Supplier.objects.get(unified_credit_code='91110000TEST00001X')
        q = supplier.qualifications.get()
        self.assertEqual((q.status, q.risk_level, q.trial_since), ('trial', 'high', date.today()))
        self.assertTrue(SupplierStatusChange.objects.filter(qualification=q, to_status='trial', approval=approval).exists())
        self.assertTrue(SupplierChangeLog.objects.filter(action='supplier_admitted', object_id=supplier.pk).exists())

    def test_admission_checks_block_duplicates_blacklist_and_gaps(self):
        existing = Supplier.objects.create(supplier_code='S9', name='旧名称', unified_credit_code='91110000TEST00001X')
        item = self.admission()
        checks = lifecycle.admission_checks(item)
        self.assertTrue(checks['blocked'])
        SupplierProfile.objects.create(supplier=existing, blacklisted=True)
        self.assertTrue(any('黑名单' in f['text'] for f in lifecycle.admission_checks(item)['findings']))
        thin = self.admission(unified_credit_code='')
        thin.unified_credit_code = ''
        thin.verification = {'method': 'site', 'team': '甲'}
        thin.prequal['integrity'] = {'result': 'fail', 'evidence': '缺廉洁承诺'}
        thin.save()
        checks = lifecycle.admission_checks(thin)
        self.assertTrue(any('人数不足' in m for m in checks['missing']))
        self.assertTrue(any('4.2.7' in f['text'] for f in checks['findings']))
        with self.assertRaises(ValidationError):
            lifecycle.submit_admission(self.initiator, thin.pk)

    def test_temporary_suspension_is_undone_when_not_approved(self):
        supplier = Supplier.objects.create(supplier_code='S2', name='乙公司')
        q = SupplierQualification.objects.create(supplier=supplier, category=self.category, risk_level='high', status='effective')
        approval = lifecycle.request_status(self.manager, supplier, [str(q.pk)], 'suspend', '电梯维保发生安全事件，先行暂停', temporary=True)
        q.refresh_from_db()
        self.assertEqual(q.status, 'suspended')
        lifecycle.act(User.objects.create_superuser('other-admin', password='x'), approval.pk, 'approve', '复核')
        lifecycle.act(self.approver, approval.pk, 'reject', '证据不足，不同意暂停')
        q.refresh_from_db()
        self.assertEqual(q.status, 'effective')
        self.assertEqual(SupplierStatusChange.objects.filter(qualification=q).count(), 2)

    def test_blacklist_needs_facts_and_marks_the_entity(self):
        supplier = Supplier.objects.create(supplier_code='S3', name='丙公司')
        q = SupplierQualification.objects.create(supplier=supplier, category=self.category, risk_level='high', status='effective')
        with self.assertRaises(ValidationError):
            lifecycle.request_status(self.initiator, supplier, [str(q.pk)], 'blacklist', '串标')
        approval = lifecycle.request_status(self.initiator, supplier, [str(q.pk)], 'blacklist', '经调查核实围标串标，证据：调查报告第3号；禁止参与全部采购三年',
                                            blacklist_until='2029-11-05', blacklist_scope='丙公司及其控股子公司')
        self.approve(approval)
        q.refresh_from_db()
        profile = SupplierProfile.objects.get(supplier=supplier)
        self.assertEqual((q.status, profile.blacklisted, str(profile.blacklist_until)), ('blacklisted', True, '2029-11-05'))

    def test_trial_to_effective_needs_the_policy_conditions(self):
        supplier = Supplier.objects.create(supplier_code='S4', name='丁公司')
        q = SupplierQualification.objects.create(supplier=supplier, category=self.category, risk_level='high', status='trial')
        ok, checks = policy.trial_check(q)
        self.assertFalse(ok)
        with self.assertRaisesMessage(ValidationError, '试用转有效条件未满足'):
            lifecycle.request_status(self.initiator, supplier, [str(q.pk)], 'to_effective', '试用期满，申请转有效')
        project = SupplierProject.objects.create(project_code='P1', name='A座装修')
        for n, amount in ((1, '60000'), (2, '50000')):
            contract = SupplierContract.objects.create(contract_number=f'C-{n}', title='装修', supplier=supplier, project=project, base_amount=Decimal(amount))
            SupplierEvaluation.objects.create(supplier=supplier, contract=contract, qualification=q, table='4.2', eval_type='completion', period='2026',
                                              total=Decimal('86'), state='confirmed', evaluator=self.initiator)
        SupplierLicense.objects.create(supplier=supplier, license_type='建筑业企业资质证书', is_key=True, expires_on=date.today() + timedelta(days=400))
        self.assertTrue(policy.trial_check(q)[0])

    def test_evaluation_is_confirmed_by_someone_else(self):
        supplier = Supplier.objects.create(supplier_code='S5', name='戊公司')
        project = SupplierProject.objects.create(project_code='P2', name='B座')
        contract = SupplierContract.objects.create(contract_number='C-9', title='维保', supplier=supplier, project=project, base_amount=Decimal('1'))
        item = SupplierEvaluation.objects.create(supplier=supplier, contract=contract, table='4.3', eval_type='periodic', period='2026H1', evaluator=self.initiator)
        lifecycle.save_evaluation(self.initiator, item, full_marks('4.3', 'good'), {'period': '2026H1'})
        with self.assertRaises(PermissionDenied):
            lifecycle.confirm_evaluation(self.initiator, item.pk)
        confirmed = lifecycle.confirm_evaluation(self.manager, item.pk)
        self.assertEqual((confirmed.state, confirmed.total), ('confirmed', Decimal('87.3')))   # 各项一位小数后合计
        with self.assertRaises(ValidationError):
            lifecycle.save_evaluation(self.manager, confirmed, full_marks('4.3'), {})

    def test_rating_submission_and_appeal_reviewer_separation(self):
        supplier = Supplier.objects.create(supplier_code='S6', name='己公司')
        project = SupplierProject.objects.create(project_code='P3', name='C座')
        contract = SupplierContract.objects.create(contract_number='C-10', title='采购', supplier=supplier, project=project, base_amount=Decimal('1'))
        evaluation = SupplierEvaluation.objects.create(supplier=supplier, contract=contract, table='4.1', eval_type='completion', period='2025', rated_year=2025,
                                                       total=Decimal('58'), grade='D', state='confirmed', evaluator=self.initiator, confirmed_by=self.manager)
        rating = lifecycle.submit_rating(self.manager, supplier, 2025, None, 'auto', 'up', '单份合同不跨年，直接采用该次分数')
        self.assertEqual((rating.grade, rating.method), ('D', 'single'))
        appeal = lifecycle.record_appeal(self.initiator, supplier, {'notified_on': '2026-11-02', 'submitted_on': '2026-11-12', 'request': '对评价分数有异议，附验收单'},
                                         target_evaluation=evaluation)
        self.assertTrue(appeal.late)
        self.assertFalse(lifecycle.can_act(self.manager, appeal.approval))   # 原确认人不能复核

    def test_ledger_export_and_import_never_overwrite(self):
        supplier = Supplier.objects.create(supplier_code='S7', name='庚公司', unified_credit_code='91110000TEST00007X')
        SupplierProfile.objects.create(supplier=supplier, bank_account='6222000000001')
        data = ledger.export_workbook(sensitive=False)
        from openpyxl import load_workbook, Workbook
        book = load_workbook(io.BytesIO(data))
        self.assertEqual(book.sheetnames, list(ledger.SHEETS))
        self.assertNotIn('6222000000001', str([c.value for row in book['主体主档'].iter_rows() for c in row]))
        upload = Workbook()
        upload.remove(upload.active)
        main = upload.create_sheet('主体主档')
        main.append(ledger.SHEETS['主体主档'])
        main.append(['N1', '新公司', '91110000TEST00008X'] + [''] * 10)
        main.append(['N2', '庚公司改名', '91110000TEST00007X'] + [''] * 10)
        quals = upload.create_sheet('品类资格')
        quals.append(ledger.SHEETS['品类资格'])
        quals.append(['N1', '新公司', '03-01', '', '', '', '北京', '', '高', '', '', '', '', '有效'])
        buffer = io.BytesIO()
        upload.save(buffer)
        buffer.seek(0)
        report = ledger.import_workbook(self.manager, buffer)
        self.assertEqual(report['created'], ['新公司'])
        self.assertTrue(any('未覆盖' in s for s in report['skipped']))
        self.assertEqual(Supplier.objects.get(pk=supplier.pk).name, '庚公司')
        licenses = upload.create_sheet('证照记录')
        licenses.append(ledger.SHEETS['证照记录'])
        licenses.append(['N1', '新公司', '安全生产许可证', 'AQ-1', '住建厅', '03-01', '2024-01-01', '2027-01-01', '关键'] + [''] * 5)
        for _ in range(2):
            again = io.BytesIO()
            upload.save(again)
            again.seek(0)
            second = ledger.import_workbook(self.manager, again)
        self.assertEqual(SupplierLicense.objects.filter(supplier__name='新公司').count(), 1)
        self.assertTrue(any('未重复登记' in s for s in second['skipped']))
        q = SupplierQualification.objects.get(supplier__name='新公司')
        self.assertEqual(q.status, 'applying')
        self.assertIn('导入建议状态：有效', q.admission_conclusion)


class AiExtractionTests(SimpleTestCase):
    def test_values_not_in_the_source_are_flagged(self):
        def call(messages, config, max_tokens=4000):
            return {'fields': {'name': {'value': '北京测试有限公司', 'quote': '名称：北京测试有限公司'},
                               'legal_representative': {'value': '张三', 'quote': '法定代表人：张三'}}}, {'model': 'fake'}
        from unittest import mock
        with mock.patch('backend.assistant.config.current', return_value={'assistant_enabled': True}):
            result = ai.extract_admission([('营业执照.docx', '名称：北京测试有限公司\n类型：有限责任公司')], call=call)
        self.assertTrue(result['fields']['name']['found'])
        self.assertFalse(result['fields']['legal_representative']['found'])


@override_settings(WORKBENCH_MODE='registry')
class PageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser('supplier-page-admin', password='x')
        self.client.force_login(self.admin)
        self.supplier = Supplier.objects.create(supplier_code='S8', name='辛公司', unified_credit_code='91110000TEST00009X')
        self.q = SupplierQualification.objects.create(supplier=self.supplier, category=SupplierCategory.objects.get(code='04-01'), risk_level='high', status='trial')
        SupplierLicense.objects.create(supplier=self.supplier, license_type='特种设备安装改造维修许可证', is_key=True, expires_on=date.today() + timedelta(days=20))
        project = SupplierProject.objects.create(project_code='P9', name='B座电梯')
        self.contract = SupplierContract.objects.create(contract_number='C-20', title='电梯维保', supplier=self.supplier, project=project, base_amount=Decimal('120000'))
        self.evaluation = SupplierEvaluation.objects.create(supplier=self.supplier, contract=self.contract, table='4.3', eval_type='periodic', period='2026H1', evaluator=self.admin)

    def test_every_supplier_page_renders_with_the_card_menu(self):
        pages = ['/suppliers/', '/suppliers/records/', f'/suppliers/records/{self.supplier.pk}/', '/suppliers/admissions/', '/suppliers/admissions/new/',
                 '/suppliers/performance/', f'/suppliers/performance/{self.contract.pk}/', '/suppliers/evaluations/', f'/suppliers/evaluations/new/?contract={self.contract.pk}',
                 f'/suppliers/evaluations/{self.evaluation.pk}/', f'/suppliers/ratings/new/?supplier={self.supplier.pk}&year=2026', '/suppliers/risk/',
                 '/suppliers/risk/settings/', '/suppliers/risk/cleanup/', '/suppliers/ledger/', '/data/pending/']
        for url in pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
        dashboard = self.client.get('/suppliers/')
        self.assertTrue(dashboard.context['nav_cards_full'])
        self.assertEqual([t['label'] for t in dashboard.context['nav_tabs']], ['供应商总览', '供应商档案', '准入管理', '合同与履约', '评价与评级', '风险与审批'])
        self.assertContains(dashboard, '智能驾驶舱：地图、画像、图谱、AI 问答')
        self.assertContains(dashboard, '供应商管理')
        inner = self.client.get(f'/suppliers/records/{self.supplier.pk}/')
        self.assertFalse(inner.context['nav_cards_full'])
        self.assertContains(inner, '到期前30日内')
        self.assertContains(inner, (date.today() + timedelta(days=20)).isoformat())   # dates as YYYY-MM-DD, not "Sept. 8"
        self.assertContains(self.client.get('/data/pending/'), '特种设备安装改造维修许可证')

    def test_reader_without_rights_cannot_open_or_change(self):
        reader = User.objects.create_user('no-supplier-rights', password='x')
        self.client.force_login(reader)
        self.assertEqual(self.client.get('/suppliers/records/').status_code, 403)
        viewer = User.objects.create_user('supplier-viewer', password='x')
        viewer.user_permissions.add(Permission.objects.get(codename='view_supplier'))
        self.client.force_login(viewer)
        self.client.post(f'/suppliers/records/{self.supplier.pk}/action/', {'action': 'license', 'license_type': '营业执照'})
        self.assertEqual(self.supplier.licenses.count(), 1)
        page = self.client.get(f'/suppliers/records/{self.supplier.pk}/')
        self.assertContains(page, '受限资料')

    def test_approval_settings_are_admin_only_and_logged(self):
        group = Group.objects.create(name='总经理（测试）')
        self.client.post('/suppliers/risk/settings/', {'matter': 'status', 'label': '总经理审批', 'group': group.pk, 'authority_reference': '公司授权文件第5条'})
        self.assertEqual(SupplierApprovalStep.objects.filter(matter='status').count(), 1)
        self.assertTrue(SupplierChangeLog.objects.filter(action='supplier_chain_step_added').exists())
