"""历史合同归集: supplier identity, contract de-duplication, attribution, confirmation and access."""
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings

from backend.core.validation import canonical_digest
from backend.suppliers import history
from backend.suppliers.models import (BusinessMasterCandidate, HistoricalContract, Supplier, SupplierAccess, SupplierChangeLog,
                                      SupplierContract, SupplierProject)
from backend.suppliers.services import effective_contracts

OLD = 'D:\\程序\\database\\融科\\融科'
COPY = 'D:\\程序\\database\\融科\\融科2025-2026合同成本'


def obs(value, path, method='DOCX_SAVED_PARAGRAPH', **extra):
    return {'value': value, 'source_path': path, 'source_sha256': 'x', 'method': method, 'locator': {'kind': 'body', 'block': 'p:3'}, **extra}


def candidate(root, folder, files, *, names=(), amounts=(), dates=(), codes=(), title=None):
    sources = [{'path': root + '\\' + folder.replace('/', '\\') + '\\' + name, 'sha256': sha, 'extension': '.' + name.rsplit('.', 1)[-1]}
               for name, sha in files]
    first = sources[0]['path']
    payload = {'package': root + '::' + folder, 'title': title or folder.split('/')[-1], 'sources': sources,
               'supplier_names': [obs(n, first) for n in names], 'amounts': [obs(a, first, scale='UNKNOWN') for a in amounts],
               'dates': [obs(d, first) for d in dates], 'contract_codes': list(codes), 'technical_only': True}
    return BusinessMasterCandidate.objects.create(kind='contract', title=payload['title'], payload=payload,
                                                  source_key=canonical_digest([root, folder]), snapshot_sha256=canonical_digest(payload))


class RuleTests(TestCase):
    def test_who_is_a_supplier(self):
        canon = history.canonical_names([{'supplier_names': [{'value': '北京甲建筑工程有限公司'}, {'value': '穆氏建筑设计（上海）有限公司'}]}])
        self.assertIsNone(history.resolve('融科物业投资有限公司', canon))            # our own side
        self.assertIsNone(history.resolve('第一太平融科物业管理（北京）有限公司', canon))
        self.assertIsNone(history.resolve('招商银行股份有限公司', canon))             # account bank
        self.assertEqual(history.resolve('邀请北京甲建筑工程有限公司', canon), '北京甲建筑工程有限公司')
        self.assertEqual(history.resolve('（盖章）北京甲建筑工程有限公司', canon), '北京甲建筑工程有限公司')
        self.assertEqual(history.resolve('）与北京甲建筑工程有限公司', canon), '北京甲建筑工程有限公司')
        self.assertEqual(history.resolve('北京市甲建筑工程有限公司', canon), '北京甲建筑工程有限公司')
        self.assertEqual(history.resolve('穆氏建筑设计(上海)有限公司', canon), '穆氏建筑设计（上海）有限公司')
        self.assertIsNone(history.resolve('承包人是指本合同中的一方', canon))

    def test_copies_and_sub_folders_of_one_contract_share_a_key(self):
        key = lambda root, folder: history.contract_key(root + '::' + folder, {}, folder.split('/')[-1])[0]
        a = key(OLD, '设备设施中心/2025年/RK-F-GC-2025-140 A座冷水机组维保合同')
        self.assertEqual(a, key(COPY, '设备设施中心/2025年/RK-F-GC-2025-140 A座冷水机组维保合同'))
        self.assertEqual(a, key(OLD, '设备设施中心/2025年/RK-F-GC-2025-140 A座冷水机组维保合同/附件'))
        self.assertEqual(key(OLD, 'A座装修改造/018  A座9层南翼VAV改造/2、合同/图纸'), key(COPY, 'A座装修改造/018  A座9层南翼VAV改造'))
        self.assertNotEqual(a, key(OLD, '设备设施中心/2025年/RK-F-GC-2025-141 另一合同'))
        self.assertEqual(history.kind_of('RK-S-KF-2025-001'), 'income')


@override_settings(WORKBENCH_MODE='registry')
class BuildAndConfirmTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('history-admin', password='fixture-only')
        self.client.force_login(self.admin)
        folder = '设备设施中心/2025年/RK-F-GC-2025-001 A座冷却塔维修合同'
        names = ['融科物业投资有限公司', '招商银行股份有限公司', '北京甲建筑工程有限公司']
        for root in (OLD, COPY):   # the same contract in both copies of the source tree
            candidate(root, folder, [('合同.docx', 'a' * 64), ('报价单.xlsx', 'b' * 64)], names=names,
                      amounts=['50000'], dates=['2025年3月1日'], codes=['RK-F-GC-2025-001'])
        candidate(OLD, 'A座装修改造/001 10层卫生间样板', [('合同.docx', 'c' * 64)], names=['北京甲建筑工程有限公司', '北京乙装饰工程有限公司'])
        candidate(OLD, '装修恢复/C座测算/117 测算', [('测算.xlsx', 'd' * 64)])
        candidate(OLD, '客服/RK-S-KF-2025-001 广告位租赁合同', [('合同.docx', 'e' * 64)], names=['北京丙广告有限公司'])
        candidate(OLD, '设备设施中心/2025年/RK-F-GC-2025-009 电梯维保合同', [('合同.docx', 'f' * 64)], names=['北京丁电梯有限公司'])
        candidate(OLD, '模拟/【模拟】业务资料包', [('模拟.docx', '0' * 64)], names=['【模拟】供应商有限公司'], title='【模拟】业务资料包')
        other = Supplier.objects.create(supplier_code='S-OTHER', name='北京戊电梯有限公司')
        SupplierContract.objects.create(contract_number='RK-F-GC-2025-009', title='电梯维保合同', supplier=other, record_state='verified',
                                        project=SupplierProject.objects.create(project_code='P-1', name='电梯'), base_amount=Decimal('1000'), evidence_reference='电梯维保合同协议书第1页',
                                        signed_date='2025-01-01')
        self.counts = history.build(self.admin)

    def test_build_groups_attributes_and_is_repeatable(self):
        c = self.counts
        self.assertEqual((c['candidates'], c['contracts']), (6, 5))      # two copies became one contract; the simulated one is left out
        self.assertEqual((c['auto'], c['pending'], c['unidentified'], c['income'], c['conflict']), (1, 1, 1, 1, 1))
        row = HistoricalContract.objects.get(code='RK-F-GC-2025-001')
        self.assertEqual((row.supplier.name, row.copies, len(row.sources)), ('北京甲建筑工程有限公司', 2, 2))
        self.assertTrue(row.supplier.supplier_code.startswith('HIS-'))
        self.assertEqual(row.facts['amount_basis'], '合同正文')
        self.assertIn('北京戊电梯有限公司', HistoricalContract.objects.get(state='conflict').reason)
        self.assertFalse(Supplier.objects.filter(name__contains='模拟').exists())
        self.assertFalse(Supplier.objects.filter(name__in=['招商银行股份有限公司', '融科物业投资有限公司', '北京丙广告有限公司']).exists())
        # Automatic links never count as contract amounts.
        self.assertEqual([r['contract'].contract_number for r in effective_contracts()], ['RK-F-GC-2025-009'])
        again = history.build(self.admin)
        self.assertEqual((again['suppliers_created'], Supplier.objects.count(), HistoricalContract.objects.count()), (0, 2, 5))

    def test_confirmation_puts_a_complete_contract_into_the_ledger_and_survives_a_rebuild(self):
        row = HistoricalContract.objects.get(code='RK-F-GC-2025-001')
        # A batch confirms who the supplier is, never an amount: dates read from files are often start or acceptance dates.
        response = self.client.post('/suppliers/history/', {'action': 'confirm_supplier', 'supplier': str(row.supplier.pk)}, follow=True)
        self.assertContains(response, '批量确认只确认供应商归属')
        row.refresh_from_db()
        self.assertEqual((row.state, row.contract), ('confirmed', None))
        self.assertEqual(effective_contracts({'supplier': row.supplier.pk}), [])
        HistoricalContract.objects.filter(pk=row.pk).update(state='auto', decided_by=None, decided_at=None)
        # Without a signing date typed from the original, the contract page also confirms attribution only.
        self.client.post(f'/suppliers/history/{row.pk}/', {'action': 'confirm', 'supplier_name': '北京甲建筑工程有限公司'})
        row.refresh_from_db()
        self.assertIsNone(row.contract)
        HistoricalContract.objects.filter(pk=row.pk).update(state='auto', decided_by=None, decided_at=None)
        response = self.client.post(f'/suppliers/history/{row.pk}/', {'action': 'confirm', 'supplier_name': '北京甲建筑工程有限公司',
                                                                     'signed_date': '2025-03-01', 'note': '核对协议书落款'}, follow=True)
        self.assertContains(response, '已作为已核实合同入台账')
        row.refresh_from_db()
        self.assertEqual((row.state, row.contract.base_amount, row.contract.record_state), ('confirmed', Decimal('50000.00'), 'verified'))
        self.assertEqual(str(row.contract.signed_date), '2025-03-01')
        self.assertEqual([r['contract'].contract_number for r in effective_contracts({'supplier': row.supplier.pk})], ['RK-F-GC-2025-001'])
        self.assertTrue(SupplierChangeLog.objects.filter(object_id=row.pk, action='history_confirm').exists())
        history.build(self.admin)
        row.refresh_from_db()
        self.assertEqual((row.state, row.decided_by, SupplierContract.objects.filter(contract_number='RK-F-GC-2025-001').count()), ('confirmed', self.admin, 1))

    def test_a_choice_among_several_parties_and_an_exclusion(self):
        pending = HistoricalContract.objects.get(state='pending')
        page = self.client.get(f'/suppliers/history/{pending.pk}/')
        self.assertContains(page, '北京乙装饰工程有限公司')
        self.client.post(f'/suppliers/history/{pending.pk}/', {'action': 'confirm', 'supplier_name': '北京乙装饰工程有限公司', 'note': '核对合同协议书第1页'})
        pending.refresh_from_db()
        self.assertEqual((pending.state, pending.supplier.name, pending.contract), ('confirmed', '北京乙装饰工程有限公司', None))  # no number or amount: attribution only
        unidentified = HistoricalContract.objects.get(state='unidentified')
        refused = self.client.post(f'/suppliers/history/{unidentified.pk}/', {'action': 'exclude', 'note': ''}, follow=True)
        self.assertContains(refused, '排除需要写明原因')
        self.client.post(f'/suppliers/history/{unidentified.pk}/', {'action': 'exclude', 'note': '测算资料，不是合同'})
        unidentified.refresh_from_db()
        self.assertEqual(unidentified.state, 'excluded')
        income = HistoricalContract.objects.get(state='income')
        self.assertContains(self.client.post(f'/suppliers/history/{income.pk}/', {'action': 'confirm'}, follow=True), '收款合同的对方是客户')

    def test_access_and_pages(self):
        row = HistoricalContract.objects.get(code='RK-F-GC-2025-001')
        record = self.client.get(f'/suppliers/records/{row.supplier.pk}/')
        self.assertContains(record, '历史合同（从合同资料归集）')
        self.assertContains(record, 'RK-F-GC-2025-001')
        self.assertContains(self.client.get('/suppliers/'), '历史合同归集')
        self.assertContains(self.client.get('/suppliers/history/?state=auto'), '北京甲建筑工程有限公司')
        # A reader limited to another supplier sees none of it and cannot confirm.
        reader = get_user_model().objects.create_user('history-reader', password='fixture-only')
        reader.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier', 'review_business_master']))
        SupplierAccess.objects.create(user=reader, supplier=Supplier.objects.get(name='北京戊电梯有限公司'))
        self.client.force_login(reader)
        listing = self.client.get('/suppliers/history/')
        self.assertNotContains(listing, '北京甲建筑工程有限公司')
        self.assertEqual(self.client.get(f'/suppliers/history/{row.pk}/').status_code, 404)
        self.assertEqual(self.client.post('/suppliers/history/', {'action': 'confirm', 'ids': [str(row.pk)]}).status_code, 403)

    def test_assistant_tools_respect_the_supplier_scope(self):
        from backend.assistant import tools
        from backend.workbench.templatetags.assistant_text import answer_html
        ctx = {'actor': self.admin, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}
        found = tools.suppliers(ctx, {'q': '北京甲建筑'})['suppliers'][0]
        self.assertEqual((found['historical_contract_count'], found['historical_contracts'][0]['number']), (1, 'RK-F-GC-2025-001'))
        self.assertTrue(found['url'].startswith('/suppliers/records/'))
        projects = tools.supplier_projects(ctx, {'q': '卫生间'})
        self.assertEqual({s['supplier'] for s in projects['suppliers']}, {'北京甲建筑工程有限公司', '北京乙装饰工程有限公司'})
        reader = get_user_model().objects.create_user('scoped-ai', password='fixture-only')
        reader.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier', 'view_nativeexcelpricecandidate']))
        SupplierAccess.objects.create(user=reader, supplier=Supplier.objects.get(name='北京戊电梯有限公司'))
        scoped = {**ctx, 'actor': reader}
        self.assertEqual(tools.suppliers(scoped, {'q': '北京甲建筑'})['suppliers'], [])
        self.assertEqual(tools.supplier_projects(scoped, {'q': '卫生间'})['suppliers'], [])
        from backend.suppliers.services import supplier_scope
        self.assertIsNotNone(supplier_scope(reader))     # so agent.run gives this account no SQL tool
        html = answer_html('见 [北京甲建筑](/suppliers/records/abc/) 和 [外部](https://example.com/x)')
        self.assertIn('<a href="/suppliers/records/abc/">北京甲建筑</a>', html)
        self.assertNotIn('href="https://example.com', html)
