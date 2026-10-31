import uuid
from copy import deepcopy
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from backend.core.models import AuditEvent
from backend.quotation.models import QuoteDraft, QuoteLine
from backend.t12 import create_request, revise_request
from backend.t15 import (reference, REFERENCE_INSUFFICIENT, NOT_COMPARABLE,
                         PRICE_RANGE_STATUS, _reference_row)
from backend.t16 import _history_value
from backend.quotation.services import reference_data


class T15ReferenceTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='t15-a')
        self.other = get_user_model().objects.create_user(username='t15-b')
        self.client.force_login(self.actor)

    def request(self, text='拆除吊顶50㎡', confirm=True):
        req, draft = create_request(self.actor, text)
        if confirm:
            revise_request(self.actor, req.id, draft.snapshot, confirm=True)
        return req

    def row(self, unit='㎡', price='125.5000'):
        return {'candidate_id': 'c1', 'revision_id': str(uuid.uuid4()), 'revision': 1,
                'snapshot_sha256': 'a' * 64, 'project_name': '历史项目',
                'stage': 'contract', 'stage_label': '合同价', 'source_file': '融科/历史.xlsx',
                'source_sha256': 'b' * 64, 'row_evidence_id': str(uuid.uuid4()),
                'contract_evidence_id': str(uuid.uuid4()), 'confirmed_by': 'reviewer',
                'status': 'HUMAN_CONFIRMED', 'name': '吊顶拆除',
                'specification': '轻钢龙骨', 'unit': unit, 'unit_price': price,
                'fields': {'name': '吊顶拆除', 'specification': '轻钢龙骨', 'unit_raw': unit,
                           'unit_price_raw': price},
                'field_states': {'name': 'confirmed', 'specification': 'confirmed',
                                 'unit_raw': 'confirmed', 'unit_price_raw': 'confirmed', 'stage': 'confirmed'},
                'context': [{'key': key, 'value': value, 'state': 'confirmed'} for key, value in
                            [('tax_basis', 'included'), ('business_date', '2024-01-01'),
                             ('supply_mode', 'labour_and_material'), ('measurement_basis', 'contract_scope')]]}

    def candidate(self, req, row):
        with patch('backend.t13.search', return_value=[row]):
            return reference(self.actor, req.id)['work_items'][0]['price_references'][0]

    def test_confirmed_precision_quantity_no_writes(self):
        req = self.request()
        before = (AuditEvent.objects.count(), QuoteDraft.objects.count(), QuoteLine.objects.count())
        ref = self.candidate(req, self.row())
        self.assertEqual(ref['historical_price'], '125.5000')
        self.assertEqual(ref['quantity'], '50')
        self.assertIn('计量单位', ref['same_conditions'])
        self.assertEqual(before, (AuditEvent.objects.count(), QuoteDraft.objects.count(), QuoteLine.objects.count()))

    def test_draft_rejected(self):
        with self.assertRaises(ValueError):
            reference(self.actor, self.request(confirm=False).id)

    def test_non_confirmed_row_rejected(self):
        row = self.row(); row['status'] = 'DRAFT'
        with patch('backend.t13.search', return_value=[row]):
            result = reference(self.actor, self.request().id)
        self.assertEqual(result['work_items'][0]['price_references'], [])

    def test_unit_conflict(self):
        self.assertEqual(self.candidate(self.request(), self.row(unit='m'))['level'], NOT_COMPARABLE)

    def test_unknown_conditions_are_insufficient(self):
        ref = self.candidate(self.request(), self.row())
        self.assertEqual(ref['level'], REFERENCE_INSUFFICIENT)
        self.assertIn('材料或设备', ref['unknown_conditions'])
        self.assertIn('施工工艺', ref['unknown_conditions'])

    def test_tax_unknown_unconfirmed_context(self):
        row = self.row(); row['context'][0]['value'] = 'unknown'
        self.assertIn('税费口径', self.candidate(self.request(), row)['unknown_conditions'])
        row['context'][0].update(value='included', state='needs_review')
        self.assertIsNone(self.candidate(self.request(), row)['tax_basis'])

    def test_single_sample_no_range(self):
        with patch('backend.t13.search', return_value=[self.row()]):
            result = reference(self.actor, self.request().id)
            item = result['work_items'][0]
            self.assertIsNone(item['price_range'])
            self.assertFalse(result['eligibility_reachability']['REFERENCE_ELIGIBLE'])
            self.assertFalse(result['eligibility_reachability']['REFERENCE_CONDITIONAL'])
            self.assertEqual(item['price_range_status'], PRICE_RANGE_STATUS)

    def test_mixed_stage_tax_no_range(self):
        rows = [self.row(), self.row()]
        rows[1]['stage'] = 'settlement'; rows[1]['context'][0]['value'] = 'excluded'
        with patch('backend.t13.search', return_value=rows):
            self.assertIsNone(reference(self.actor, self.request().id)['work_items'][0]['price_range'])

    def test_multi_item_independent(self):
        with patch('backend.t13.search', side_effect=[[self.row()], []]) as search:
            result = reference(self.actor, self.request('拆除吊顶50㎡，新建吊顶45㎡').id)
        self.assertEqual(search.call_count, 2)
        self.assertEqual([r['quantity'] for r in result['work_items']], ['50', '45'])
        self.assertEqual(result['work_items'][1]['price_references'], [])

    def test_empty_and_no_work_item(self):
        with patch('backend.t13.search', return_value=[]):
            self.assertEqual(reference(self.actor, self.request().id)['work_items'][0]['price_references'], [])
            self.assertEqual(reference(self.actor, self.request('A座8层装修恢复，约50㎡').id)['work_items'], [])

    def test_http_idor_revision_draft(self):
        req = self.request()
        url = f'/requests/{req.id}/historical-cases/?reference=1'
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(self.actor)
        for suffix in ['&revision=999', '&revision=bad', '&revision=1']:
            self.assertEqual(self.client.get(url + suffix).status_code, 404)

    def test_http_renders_evidence(self):
        row = self.row()
        with patch('backend.t13.search', return_value=[row]):
            response = self.client.get(f'/requests/{self.request().id}/historical-cases/?reference=1')
        self.assertContains(response, '125.5000')
        self.assertContains(response, REFERENCE_INSUFFICIENT)
        self.assertContains(response, '/evidence/' + row['row_evidence_id'])

    def test_http_reference_mode_is_visible_without_reference_records(self):
        with patch('backend.t13.search', return_value=[]):
            response = self.client.get(f'/requests/{self.request().id}/historical-cases/?reference=1')
        self.assertContains(response, '历史价格参考')
        self.assertContains(response, PRICE_RANGE_STATUS)

    def test_limits_before_search(self):
        req = self.request()
        snapshot = deepcopy(req.revisions.last().snapshot)
        snapshot['work_items'] *= 21
        revise_request(self.actor, req.id, snapshot, confirm=True)
        with patch('backend.t13.search') as search:
            response = self.client.get(f'/requests/{req.id}/historical-cases/?reference=1')
        self.assertContains(response, '20个工作项', status_code=400)
        search.assert_not_called()

    def test_invalid_price(self):
        for price in ['NaN', 'Infinity', '-1', 'bad']:
            self.assertIn('有效历史单价', self.candidate(self.request(), self.row(price=price))['unknown_conditions'])

    def test_reference_data_propagates_stage_from_confirmed_search_fields(self):
        row = self.row()
        row.update({
            'prices': [
                {'key': key, 'value': value, 'state': 'confirmed'}
                for key, value in {
                    'name': '吊顶拆除', 'specification': '轻钢龙骨', 'unit_raw': '㎡',
                    'quantity_raw': '50', 'unit_price_raw': '125.5000', 'amount_raw': '6275',
                }.items()
            ],
            'revision': 1, 'revision_id': str(uuid.uuid4()), 'snapshot_sha256': 'a' * 64,
            'contract_id': str(uuid.uuid4()), 'profession': '装饰', 'scope': 'A座8层',
            'building_floor': 'A座8层', 'source_sha256': 'b' * 64,
            'row_position': '1', 'contract_position': '1', 'contract_evidence_id': str(uuid.uuid4()),
            'row_evidence_id': str(uuid.uuid4()), 'confirmed_by': 'reviewer',
            'confirmed_at': '2024-01-01T00:00:00+00:00', 'unresolved': [],
        })
        row['confirmed_search_fields'] = {
            'stage': {'value': 'contract', 'state': 'confirmed'},
        }
        data = reference_data(row)
        self.assertEqual(data['field_states']['stage'], 'confirmed')

        candidate = dict(data, comparability='POTENTIAL_MATCH',
                         same_conditions=[], different_conditions=[], unknown_conditions=[])
        price_reference = _reference_row({'description': '拆除吊顶'}, candidate)
        self.assertNotIn('历史价格阶段', price_reference['unknown_conditions'])
        self.assertEqual(_history_value(data, 'stage'), ('contract', True))
