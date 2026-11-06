"""合同金额归集: traceable amount candidates, anomaly batches, verification into the ledger and separate totals."""
import hashlib
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase, override_settings

from backend.core.validation import canonical_digest
from backend.suppliers import contract_amounts as ca
from backend.suppliers import history
from backend.suppliers.models import BusinessMasterCandidate, HistoricalContract, Supplier, SupplierAccess
from backend.suppliers.services import effective_contracts

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'


def docx(path, paragraphs):
    body = ''.join(f'<w:p><w:r><w:t>{p}</w:t></w:r></w:p>' for p in paragraphs)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('word/document.xml', f'<?xml version="1.0"?><w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>')
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ClauseTests(TestCase):
    def test_capitals(self):
        self.assertEqual(ca.upper_value('壹拾贰万叁仟肆佰伍拾陆元柒角捌分'), Decimal('123456.78'))
        self.assertEqual(ca.upper_value('叁拾肆万捌仟元整'), Decimal('348000'))
        self.assertEqual(ca.upper_value('壹佰肆拾柒万零贰佰叁拾贰元捌角壹分'), Decimal('1470232.81'))
        self.assertIsNone(ca.upper_value('壹拾贰万'))   # no 元: not an amount

    def test_tax_inclusive_total_is_chosen_and_parts_are_labelled(self):
        found = ca.clause_amounts('合同总价为：￥63,798.67元（大写：陆万叁仟柒佰玖拾捌元陆角柒分），其中不含税金额56459.00元，税额7339.67元。')
        labels = {f['value']: f['tax'] for f in found}
        self.assertEqual(labels, {Decimal('63798.67'): '', Decimal('56459.00'): 'excl', Decimal('7339.67'): 'tax'})
        self.assertEqual(ca.choose(found)[0], Decimal('63798.67'))
        found = ca.clause_amounts('不含税总价14660.00元，税率9%，税费1319.40元，含税总价15979.40元')
        self.assertEqual(ca.choose(found)[0], Decimal('15979.40'))
        found = ca.clause_amounts('合同总价为壹万玖仟零捌拾元整（大写）即19,080（小写）。其中不含税金额为18000元，税额为1080元。')
        self.assertEqual(ca.choose(found)[0], Decimal('19080'))
        # A payment instalment is not the contract price.
        found = ca.clause_amounts('合同总价款为人民币含税：43800元（大写：肆万叁仟捌佰元）。甲方向乙方支付合同总价的50%作为预付款，即人民币21900元。')
        self.assertEqual(ca.choose(found)[0], Decimal('43800'))

    def test_an_amount_stated_once_has_no_cross_check(self):
        once = ca.clause_amounts('年度总价不超过12,000元。')
        self.assertEqual(ca.cross_check(once, Decimal('12000')), '')
        twice = ca.clause_amounts('合同总价为：￥50,000.00元（大写：伍万元整）')
        self.assertEqual(ca.cross_check(twice, Decimal('50000.00')), '大写与小写金额一致')

    def test_a_label_does_not_reach_past_its_clause(self):
        found = ca.clause_amounts('原合同不含税金额不变，补充协议总金额变更为：86814.16元（大写：捌万陆仟捌佰壹拾肆元壹角陆分）')
        self.assertEqual({f['value']: f['tax'] for f in found}, {Decimal('86814.16'): ''})

    def test_capitals_and_figures_that_disagree_are_an_anomaly(self):
        found = ca.clause_amounts('合同金额：RMB1,470,230.81大写：人民币壹佰肆拾柒万零贰佰叁拾贰元捌角壹分，其中：不含税金额：1,348,835.61元')
        value, why = ca.choose(found)
        self.assertIsNone(value)
        self.assertIn('大写与小写金额不一致', why)


@override_settings(WORKBENCH_MODE='registry')
class AmountFlowTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.admin = get_user_model().objects.create_superuser('amount-admin', password='fixture-only')
        self.client.force_login(self.admin)
        d = Path(self.tmp.name)
        self.rows = {}
        specs = {
            'RK-F-GC-2025-001 冷却塔维修合同': [('冷却塔维修合同.docx', ['甲方：融科物业投资有限公司', '乙方：北京甲建筑工程有限公司',
                                                               '合同总价为：￥50,000.00元（大写：伍万元整），其中不含税金额为44247.79元，税额为5752.21元。'])],
            'RK-F-GC-2025-002 两份合同': [('一号合同.docx', ['乙方：北京甲建筑工程有限公司', '合同总价为：￥10,000.00元']),
                                       ('二号合同.docx', ['乙方：北京甲建筑工程有限公司', '合同总价为：￥20,000.00元'])],
            'RK-F-GC-2026-003 无金额合同': [('协议书.docx', ['乙方：北京甲建筑工程有限公司', '双方友好协商。'])],
            'RK-F-GC-2026-004 扫描件合同': [('合同.pdf', None)],
        }
        for folder, files in specs.items():
            sources = []
            for name, paragraphs in files:
                path = d / folder / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if paragraphs is None:
                    path.write_bytes(b'%PDF-1.4 scan')
                    sha = hashlib.sha256(path.read_bytes()).hexdigest()
                else:
                    sha = docx(path, paragraphs)
                sources.append({'path': str(path), 'sha256': sha, 'extension': path.suffix})
            payload = {'package': str(d) + '::设备设施中心/' + folder, 'title': folder, 'sources': sources,
                       'supplier_names': [{'value': '北京甲建筑工程有限公司', 'source_path': sources[0]['path'], 'source_sha256': sources[0]['sha256'],
                                           'method': 'DOCX_SAVED_PARAGRAPH', 'locator': {'kind': 'body', 'block': 'p:2'}}],
                       'amounts': [], 'dates': [], 'contract_codes': [folder.split(' ')[0]], 'technical_only': True}
            BusinessMasterCandidate.objects.create(kind='contract', title=folder, payload=payload, source_key=canonical_digest([folder]),
                                                   snapshot_sha256=canonical_digest(payload))
        self.counts = history.build(self.admin)
        self.client.post('/suppliers/history/', {'action': 'confirm_supplier', 'supplier': str(Supplier.objects.get(name='北京甲建筑工程有限公司').pk)})
        self.row = lambda code: HistoricalContract.objects.get(code=code)

    def test_amount_states_evidence_and_separate_totals(self):
        self.assertEqual(self.counts['amounts'], {'extracted': 1, 'multiple': 1, 'missing': 2})
        row = self.row('RK-F-GC-2025-001')
        self.assertEqual((row.state, row.amount_state, row.extracted_amount, row.amount_year), ('confirmed', 'extracted', Decimal('50000.00'), 2025))
        self.assertEqual((row.amount_evidence['locator'], row.amount_evidence['sha256']), ('p:3', row.sources[0]['sha256']))
        self.assertIn('合同总价为', row.amount_evidence['snippet'])
        self.assertIn('2 份合同文书，金额不同', self.row('RK-F-GC-2025-002').amount_reason)
        self.assertEqual(self.row('RK-F-GC-2026-003').amount_reason, '合同文书中没有找到金额条款')
        self.assertEqual(self.row('RK-F-GC-2026-004').amount_reason, '合同只有 PDF 扫描件（不做 OCR）')
        totals = ca.totals(HistoricalContract.objects.all())
        self.assertEqual((totals['verified'], totals['extracted'], totals['extracted_n'], totals['anomaly_n']), (0, Decimal('50000.00'), 1, 3))
        self.assertEqual(effective_contracts(), [])   # extracted amounts never reach the formal totals
        supplier = row.supplier
        self.assertEqual(ca.yearly(supplier)[0]['year'], 2026)
        y2025 = next(y for y in ca.yearly(supplier) if y['year'] == 2025)
        self.assertEqual((y2025['verified'], y2025['extracted'], y2025['anomaly_n']), (0, Decimal('50000.00'), 1))
        # The pages show both, apart, and the confirmed state says what was confirmed.
        page = self.client.get('/suppliers/history/')
        self.assertContains(page, '供应商归属已确认')
        self.assertContains(self.client.get('/suppliers/history/amounts/'), '提取金额（未核实）')
        anomaly = self.client.get('/suppliers/history/amounts/?tab=anomaly')
        self.assertContains(anomaly, '文件夹中有 N 份合同文书，金额不同')
        record = self.client.get(f'/suppliers/records/{supplier.pk}/')
        self.assertContains(record, '年度合同统计')
        self.assertContains(record, '50000.00')

    def test_bulk_verification_rejects_anomalous_amount_even_with_date(self):
        row = self.row('RK-F-GC-2025-002')  # Two contract documents, conflicting totals
        url = '/suppliers/history/amounts/?tab=verify'
        response = self.client.post(url, {'action': 'verify', 'ids': [str(row.pk)],
            f'amount_{row.pk}': '20000.00', f'signed_{row.pk}': '2025-03-01',
            'back': url}, follow=True)
        self.assertContains(response, '不能批量核实')
        row.refresh_from_db()
        self.assertEqual(row.amount_state, 'multiple')
        self.assertIsNone(row.contract_id)
        self.assertEqual(effective_contracts(), [])

    def test_bulk_verification_rejects_amount_changed_from_extracted_total(self):
        row = self.row('RK-F-GC-2025-001')
        url = '/suppliers/history/amounts/?tab=verify'
        response = self.client.post(url, {'action': 'verify', 'ids': [str(row.pk)],
            f'amount_{row.pk}': '99999.00', f'signed_{row.pk}': '2025-03-01',
            'back': url}, follow=True)
        self.assertContains(response, '填报金额与提取金额不一致')
        row.refresh_from_db()
        self.assertEqual(row.amount_state, 'extracted')
        self.assertIsNone(row.contract_id)
        self.assertEqual(effective_contracts(), [])

    def test_cannot_choose_an_amount_from_a_non_anomalous_record(self):
        row = self.row('RK-F-GC-2025-001')
        response = self.client.post('/suppliers/history/amounts/',
            {'action': 'choose', 'row': str(row.pk), 'amount': '50000.00',
             'note': '确认合同正文金额'}, follow=True)
        self.assertContains(response, '只有金额存在歧义的合同才能选定候选金额')
        row.refresh_from_db()
        self.assertEqual(row.amount_state, 'extracted')
        self.assertIsNone(row.amount_chosen_by_id)

    def test_batch_verification_needs_a_signing_date_and_then_counts(self):
        row = self.row('RK-F-GC-2025-001')
        url = '/suppliers/history/amounts/?tab=verify'
        response = self.client.post(url, {'action': 'verify', 'ids': [str(row.pk)], f'amount_{row.pk}': '50000.00', 'back': url}, follow=True)
        self.assertContains(response, '没有填写签订日期')
        self.assertEqual(effective_contracts(), [])
        response = self.client.post(url, {'action': 'verify', 'ids': [str(row.pk)], f'amount_{row.pk}': '50000.00', f'signed_{row.pk}': '2025-03-01',
                                          'back': url}, follow=True)
        self.assertContains(response, '已核实 1 份合同')
        row.refresh_from_db()
        self.assertEqual((row.amount_state, row.contract.base_amount, row.contract.record_state), ('verified', Decimal('50000.00'), 'verified'))
        self.assertIn('提取金额经人工核对', row.contract.evidence_reference)
        self.assertEqual([r['contract'].contract_number for r in effective_contracts()], ['RK-F-GC-2025-001'])
        totals = ca.totals(HistoricalContract.objects.all())
        self.assertEqual((totals['verified'], totals['verified_n'], totals['extracted_n']), (Decimal('50000.00'), 1, 0))
        # A rebuild keeps the ledger link and the verified state.
        ca.build(self.admin)
        row.refresh_from_db()
        self.assertEqual((row.amount_state, row.extracted_amount), ('verified', Decimal('50000.00')))

    def test_choosing_one_of_several_amounts_stays_unverified(self):
        row = self.row('RK-F-GC-2025-002')
        refused = self.client.post('/suppliers/history/amounts/', {'action': 'choose', 'row': str(row.pk), 'amount': '20000.00', 'note': ''}, follow=True)
        self.assertContains(refused, '请写明选择依据')
        self.client.post('/suppliers/history/amounts/', {'action': 'choose', 'row': str(row.pk), 'amount': '99.00', 'note': '协议书合同总价'})
        row.refresh_from_db()
        self.assertEqual(row.amount_state, 'multiple')   # only a value found in the documents can be chosen
        self.client.post('/suppliers/history/amounts/', {'action': 'choose', 'row': str(row.pk), 'amount': '20000.00', 'note': '二号合同为现行合同'})
        row.refresh_from_db()
        self.assertEqual((row.amount_state, row.extracted_amount, row.amount_chosen_by), ('chosen', Decimal('20000.00'), self.admin))
        ca.build(self.admin)
        row.refresh_from_db()
        self.assertEqual(row.amount_state, 'chosen')       # a person's choice survives a rebuild
        self.assertEqual(effective_contracts(), [])

    def test_scoped_accounts_and_the_assistant(self):
        from backend.assistant import tools
        reader = get_user_model().objects.create_user('amount-reader', password='fixture-only')
        reader.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier', 'review_business_master']))
        other = Supplier.objects.create(supplier_code='S-OTHER', name='北京戊电梯有限公司')
        SupplierAccess.objects.create(user=reader, supplier=other)
        self.client.force_login(reader)
        page = self.client.get('/suppliers/history/amounts/')
        self.assertNotContains(page, '冷却塔维修合同')
        row = self.row('RK-F-GC-2025-001')
        self.assertEqual(self.client.post('/suppliers/history/amounts/', {'action': 'verify', 'ids': [str(row.pk)]}).status_code, 403)
        ctx = {'actor': self.admin, 'allowed_pdf': [], 'records': set(), 'files_read': set(), 'files': None, 'can_sql': True}
        found = tools.suppliers(ctx, {'q': '北京甲建筑'})['suppliers'][0]
        contract = next(c for c in found['historical_contracts'] if c['number'] == 'RK-F-GC-2025-001')
        self.assertEqual((contract['extracted_amount_unverified'], contract['amount_state']), ('50000.00', '提取金额'))
        year = next(y for y in found['yearly'] if y['year'] == 2025)
        self.assertEqual((year['verified_amount'], year['extracted_amount_unverified']), ('0', '50000.00'))
        self.assertEqual(tools.suppliers({**ctx, 'actor': reader}, {'q': '北京甲建筑'})['suppliers'], [])
