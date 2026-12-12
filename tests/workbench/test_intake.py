"""资料中心: one upload entry, automatic master-data confirmation, one pending list."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from backend.core.models import AuditEvent
from backend.core.validation import canonical_digest
from backend.suppliers import master_data
from backend.suppliers.models import BusinessMasterCandidate, Supplier, SupplierContract
from backend.suppliers.spreadsheet_import import detect_kind

PATH = r'D:\资料\水景\合同.docx'


def candidate(kind='contract', title='RK-F-GC-2025-106 B座水景设备维保合同', **fields):
    payload = {'package': r'D:\资料::B座水景维保', 'title': title, 'sources': [{'path': PATH}]}
    if kind == 'supplier':
        payload = {'name': title, 'sources': [{'path': PATH}], 'observations': [{'value': title, 'source_path': PATH}]}

    def facts(*values):
        return [{'value': v, 'source_path': PATH, 'locator': {'kind': 'body', 'block': 'p:5'}} for v in values]
    payload.update({key: facts(*values) for key, values in fields.items()})
    return BusinessMasterCandidate.objects.create(kind=kind, title=title, source_key=canonical_digest([kind, title, fields]),
                                                  payload=payload, snapshot_sha256=canonical_digest(payload))


CLEAN = {'supplier_names': ['融科物业投资有限公司', '北京京海鼎峰康体设备开发有限公司'], 'contract_codes': ['RK-F-GC-2025-106'],
         'amounts': ['38160'], 'dates': ['2025-08-01']}


def csv_upload(text, name='台账.csv'):
    return SimpleUploadedFile(name, text.encode('utf-8-sig'), content_type='text/csv')


class DetectKindTests(TestCase):
    def test_ledger_templates_are_recognized_by_their_header(self):
        self.assertEqual(detect_kind(csv_upload('合同编号,合同名称,供应商编号,项目编号,签订日期,合同金额\n')), 'contract')
        self.assertEqual(detect_kind(csv_upload('供应商编号,供应商名称,地区\n')), 'supplier')

    def test_anything_else_is_a_price_list(self):
        self.assertIsNone(detect_kind(csv_upload('序号,项目名称,单位,数量,单价\n')))
        self.assertIsNone(detect_kind(SimpleUploadedFile('报价.xlsx', b'not a workbook')))
        self.assertIsNone(detect_kind(SimpleUploadedFile('旧报价.xls', b'\xd0\xcf\x11\xe0')))

    def test_detection_leaves_the_file_readable(self):
        upload = csv_upload('供应商编号,供应商名称\n')
        detect_kind(upload)
        self.assertTrue(upload.read().startswith('\ufeff供应商编号'.encode()))


@override_settings(WORKBENCH_MODE='registry')
class AutoConfirmTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('master-reviewer', password='fixture-only')
        self.user.user_permissions.add(Permission.objects.get(codename='review_business_master'))

    def test_a_contract_with_one_value_per_fact_is_confirmed_and_audited(self):
        item = candidate(**CLEAN)
        supplier_name = candidate('supplier', '北京京海鼎峰康体设备开发有限公司')
        owner_name = candidate('supplier', '融科物业投资有限公司')
        confirmed, problems = master_data.auto_confirm(self.user)
        self.assertEqual(confirmed, 2)
        contract = SupplierContract.objects.get(contract_number='RK-F-GC-2025-106')
        self.assertEqual((contract.base_amount, contract.supplier.name, str(contract.signed_date)), (Decimal('38160'), '北京京海鼎峰康体设备开发有限公司', '2025-08-01'))
        self.assertEqual(item.decisions.get().data['auto_rule'], master_data.AUTO_RULE)
        self.assertEqual(supplier_name.decisions.get().supplier_id, contract.supplier_id)
        # The owner's own company is set aside automatically, with an audited reason, instead of waiting for a person.
        self.assertNotIn(owner_name.pk, problems)
        self.assertEqual(owner_name.decisions.get().outcome, 'returned')
        self.assertIn(master_data.AUTO_RULE, owner_name.decisions.get().reason)
        self.assertEqual(AuditEvent.objects.filter(operation='business.master.confirmed').count(), 2)
        self.assertFalse(AuditEvent.objects.filter(operation='business.master.confirmed', payload__price_approval=True).exists())

    def test_ambiguous_or_implausible_facts_stay_pending_with_a_reason(self):
        cases = {
            '供应商名称有2个': {**CLEAN, 'supplier_names': ['甲公司有限公司', '乙公司有限公司']},
            '资料中没有识别到合同金额': {**CLEAN, 'amounts': []},
            '签订日期有2个': {**CLEAN, 'dates': ['2025-08-01', '2025-09-01']},
            '合同金额只有10元': {**CLEAN, 'amounts': ['10']},
            '供应商名称像句子片段': {**CLEAN, 'supplier_names': ['鉴于你方作为发包人与北京某某有限公司']},
        }
        for index, (reason, fields) in enumerate(cases.items()):
            item = candidate(title=f'候选{index}', **fields)
            self.assertTrue(master_data.auto_plan(item)[1].startswith(reason), (reason, master_data.auto_plan(item)))
        self.assertEqual(master_data.auto_confirm(self.user)[0], 0)
        self.assertFalse(SupplierContract.objects.exists())

    def test_a_quote_sheet_total_is_not_taken_as_the_contract_amount(self):
        item = candidate(**{**CLEAN, 'amounts': []})
        payload = dict(item.payload)
        payload['amounts'] = [{'value': '38160', 'source_path': PATH, 'method': 'NATIVE_SAVED_CELLS', 'locator': {'kind': 'excel'}}]
        sheet = BusinessMasterCandidate.objects.create(kind='contract', title='报价表合计', source_key=canonical_digest(['sheet']), payload=payload,
                                                       snapshot_sha256=canonical_digest(payload))
        self.assertIn('报价表合计', master_data.auto_plan(sheet)[1])
        self.assertEqual(master_data.propose(sheet)['amount_basis'], '报价表合计，需核对是否为合同总价')

    def test_a_number_already_in_the_ledger_with_other_facts_is_a_conflict(self):
        candidate(**CLEAN)
        master_data.auto_confirm(self.user)
        changed = candidate(title='同编号不同金额', **{**CLEAN, 'amounts': ['48160']})
        self.assertIn('不一致', master_data.auto_plan(changed)[1])
        same = candidate(title='同编号同信息', **CLEAN)
        self.assertIsNone(master_data.auto_plan(same)[1])
        master_data.auto_confirm(self.user)
        self.assertEqual(SupplierContract.objects.count(), 1)
        self.assertEqual(same.decisions.get().contract_id, SupplierContract.objects.get().pk)

    def test_automatic_confirmation_needs_the_master_data_permission(self):
        other = get_user_model().objects.create_user('no-rights', password='fixture-only')
        candidate(**CLEAN)
        with self.assertRaises(Exception):
            master_data.auto_confirm(other)
        self.assertFalse(Supplier.objects.exists())


def package_copy(root, sha='a' * 64, title='012 A座5层装修恢复'):
    path = root + r'\装修恢复\012\报价.xls'
    payload = {'package': root + '::装修恢复/012', 'title': title, 'sources': [{'path': path, 'sha256': sha}]}
    return BusinessMasterCandidate.objects.create(kind='contract', title=title, source_key=canonical_digest(['copy', root, sha]),
                                                  payload=payload, snapshot_sha256=canonical_digest(payload))


@override_settings(WORKBENCH_MODE='registry')
class DuplicateCopyTests(TestCase):
    """The same files read from two folders are one package: listed once, handled once."""
    def setUp(self):
        self.user = get_user_model().objects.create_user('copy-reviewer', password='fixture-only')
        self.user.user_permissions.add(Permission.objects.get(codename='review_business_master'))
        self.retired = package_copy(r'D:\程序\database\融科\融科')
        self.kept = package_copy(r'D:\程序\database\融科\融科2025-2026合同成本')

    def test_a_package_read_twice_is_listed_once_from_the_kept_folder(self):
        self.assertEqual(list(master_data.pending_candidates(self.user)), [self.kept])

    def test_handling_one_copy_settles_every_copy(self):
        master_data.return_checked(self.user, self.retired.pk, '不是合同资料')
        self.assertFalse(master_data.pending_candidates(self.user).exists())

    def test_different_files_with_the_same_name_stay_separate(self):
        other = package_copy(r'D:\程序\database\融科\融科2025-2026合同成本', sha='b' * 64)
        self.assertEqual(set(master_data.pending_candidates(self.user)), {self.kept, other})

    def test_banks_and_account_numbers_are_not_proposed_as_the_supplier(self):
        item = candidate(title='隔油池维保', supplier_names=['中国工商银行股份有限公司', '1453515548005北京欧力乐环保科技有限公司'])
        proposal = master_data.propose(item)
        self.assertEqual(proposal['supplier_name'], '北京欧力乐环保科技有限公司')
        self.assertEqual(proposal['other_suppliers'], [])

    def test_reasons_with_different_counts_form_one_group(self):
        from backend.workbench.intake_views import master_problems
        candidate(title='三家供应商', supplier_names=['北京甲建设有限公司', '北京乙建设有限公司', '北京丙建设有限公司'])
        candidate(title='两家供应商', supplier_names=['北京甲建设有限公司', '北京乙建设有限公司'])
        reasons = {g['reason']: g['count'] for g in master_problems(self.user)}
        self.assertEqual(reasons.get('供应商名称有多个，需人工选定'), 2)


@override_settings(WORKBENCH_MODE='registry')
class IntakePageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user('intake', password='fixture-only')
        for codename in ('view_nativeexcelpricecandidate', 'add_nativeexcelsource', 'add_nativeexcelpricecandidate', 'add_nativeexcelpartialpriceevidence',
                         'review_business_master', 'add_suppliercontract', 'add_supplier'):
            self.user.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(self.user)

    def test_upload_routes_a_ledger_to_the_ledger_import(self):
        response = self.client.post('/data/upload/', {'files': [csv_upload('供应商编号,供应商名称,业务类别\nS-001,北京测试幕墙有限公司,engineering\n')]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '台账（供应商档案）')
        self.assertTrue(Supplier.objects.filter(supplier_code='S-001').exists())
        self.assertEqual(response.context['nav_module']['key'], 'data')

    def test_pending_lists_master_data_by_reason_and_confirms_in_one_click(self):
        candidate(**CLEAN)
        candidate(title='缺金额', **{**CLEAN, 'amounts': []})
        page = self.client.get('/data/pending/')
        self.assertContains(page, '无冲突，可自动确认 · 1 条')
        self.assertContains(page, '资料中没有识别到合同金额 · 1 条')
        response = self.client.post('/data/pending/auto-confirm/', follow=True)
        self.assertContains(response, '已自动确认 1 条')
        self.assertNotContains(response, '无冲突，可自动确认')


@override_settings(WORKBENCH_MODE='registry')
class PendingBatchTests(TestCase):
    def setUp(self):
        import tempfile
        self.user = get_user_model().objects.create_user('pending-batch', password='fixture-only')
        for codename in ('view_nativeexcelpricecandidate', 'review_business_master', 'add_nativeexcelsource'):
            self.user.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(self.user)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.override = override_settings(WORKBENCH_ROOT=self.temp.name); self.override.enable(); self.addCleanup(self.override.disable)

    def test_proposal_picks_the_most_supported_facts(self):
        item = candidate(**{**CLEAN, 'supplier_names': ['融科物业投资有限公司', '北京京海鼎峰康体设备开发有限公司', '北京京海鼎峰康体设备开发有限公司', '北京另一家有限公司'],
                            'amounts': ['38160', '38160', '120']})
        p = master_data.propose(item)
        self.assertEqual((p['supplier_name'], p['contract_number'], p['amount'], p['signed_date']),
                         ('北京京海鼎峰康体设备开发有限公司', 'RK-F-GC-2025-106', '38160', '2025-08-01'))
        self.assertEqual(p['other_suppliers'], ['北京另一家有限公司'])
        self.assertTrue(p['complete'])

    def test_checked_rows_are_confirmed_with_corrections_and_unchecked_declaration_is_refused(self):
        item = candidate(**{**CLEAN, 'amounts': []})
        page = self.client.get('/data/pending/')
        self.assertContains(page, '让 AI 读原件')
        form = {'selected': [str(item.pk)], 'action': 'confirm', f'{item.pk}-supplier_name': '北京京海鼎峰康体设备开发有限公司',
                f'{item.pk}-contract_number': 'RK-F-GC-2025-106', f'{item.pk}-amount': '38160', f'{item.pk}-signed_date': '2025-08-01',
                f'{item.pk}-title': item.title, f'{item.pk}-project_name': 'B座水景维保', f'{item.pk}-evidence_path': PATH}
        response = self.client.post('/data/pending/contracts/', form, follow=True)
        self.assertContains(response, '我已核对原件')
        self.assertFalse(SupplierContract.objects.exists())
        response = self.client.post('/data/pending/contracts/', {**form, 'checked_originals': 'yes'}, follow=True)
        self.assertContains(response, '已确认入台账 1 条')
        contract = SupplierContract.objects.get()
        self.assertEqual(contract.base_amount, Decimal('38160'))
        decision = item.decisions.get()
        self.assertEqual((decision.actor_id, decision.data['confirmed_from']), (self.user.pk, 'pending_list'))

    def test_rows_can_be_set_aside_in_bulk(self):
        items = [candidate(title=f'资料{i}', **CLEAN) for i in range(2)]
        self.client.post('/data/pending/contracts/', {'selected': [str(i.pk) for i in items], 'action': 'return', 'note': '不是合同'})
        self.assertEqual([i.decisions.get().outcome for i in items], ['returned', 'returned'])

    def test_an_uploaded_word_contract_becomes_a_candidate_the_assistant_can_read(self):
        import io, zipfile
        buffer = io.BytesIO()
        body = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                '<w:p><w:r><w:t>乙方：北京测试机电工程有限公司</w:t></w:r></w:p><w:p><w:r><w:t>合同金额：人民币56000元</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>签订日期：2025年3月8日</w:t></w:r></w:p></w:body></w:document>')
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('word/document.xml', body)
        upload = SimpleUploadedFile('RK-F-GC-2025-201 测试维保合同.docx', buffer.getvalue())
        response = self.client.post('/data/upload/', {'files': [upload]})
        self.assertContains(response, '已登记为合同候选')
        item = BusinessMasterCandidate.objects.get(title='RK-F-GC-2025-201 测试维保合同')
        p = master_data.propose(item)
        self.assertEqual((p['supplier_name'], p['contract_number'], p['amount'], p['signed_date']),
                         ('北京测试机电工程有限公司', 'RK-F-GC-2025-201', '56000', '2025-03-08'))
        from backend.assistant import tools
        ctx = {'actor': self.user, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': [], 'can_sql': False}
        text = tools.run('read_file', ctx, {'path': p['files'][0]})['text']
        self.assertIn('合同金额：人民币56000元', text)


@override_settings(WORKBENCH_MODE='registry')
class BusinessLedgerImportTests(TestCase):
    """Project and contract ledgers are kept in 供应商管理 → 台账; 上传资料 still recognises them by header."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('ledger-importer', password='fixture-only')
        for codename in ('view_supplier', 'add_supplier', 'add_supplierproject', 'add_suppliercontract', 'add_nativeexcelsource'):
            self.user.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(self.user)

    def test_templates_import_validation_and_rollback(self):
        page = self.client.get('/suppliers/ledger/')
        self.assertContains(page, '项目、合同等业务台账导入')
        for kind in ('supplier', 'project', 'contract', 'adjustment', 'quotation'):
            self.assertContains(page, f'/suppliers/import/template/{kind}/')
            self.assertEqual(self.client.get(f'/suppliers/import/template/{kind}/').status_code, 200)
        self.client.post('/suppliers/ledger/', {'action': 'business', 'kind': 'supplier',
                                                'file': csv_upload('供应商编号,供应商名称,业务类别\nS-101,北京测试幕墙有限公司,engineering\n')})
        self.assertTrue(Supplier.objects.filter(supplier_code='S-101').exists())
        # The second row names a supplier that does not exist: the whole batch is rolled back, the first row included.
        response = self.client.post('/suppliers/ledger/', {'action': 'business', 'kind': 'supplier',
                                                           'file': csv_upload('供应商编号,供应商名称,业务类别\nS-102,北京测试石材有限公司,engineering\nS-101,重复编号有限公司,engineering\n')}, follow=True)
        self.assertContains(response, '整批已回滚')
        self.assertFalse(Supplier.objects.filter(supplier_code='S-102').exists())
        self.assertEqual(Supplier.objects.get(supplier_code='S-101').name, '北京测试幕墙有限公司')   # never overwritten

    def test_an_account_limited_to_some_suppliers_cannot_batch_import(self):
        from backend.suppliers.models import SupplierAccess
        SupplierAccess.objects.create(user=self.user, supplier=Supplier.objects.create(supplier_code='OWN', name='本人供应商'))
        response = self.client.post('/suppliers/ledger/', {'action': 'business', 'kind': 'supplier',
                                                           'file': csv_upload('供应商编号,供应商名称,业务类别\nS-201,北京测试玻璃有限公司,engineering\n')})
        self.assertEqual(response.status_code, 403)
        response = self.client.post('/data/upload/', {'files': [csv_upload('供应商编号,供应商名称,业务类别\nS-202,北京测试门窗有限公司,engineering\n')]})
        self.assertContains(response, '不能执行跨供应商批量导入')
        self.assertFalse(Supplier.objects.filter(supplier_code__in=['S-201', 'S-202']).exists())
