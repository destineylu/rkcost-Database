import uuid
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from backend.core.models import AuditEvent
from backend.quotation.models import QuoteDraft, QuoteLine
from backend.t12 import create_request, revise_request
from backend.t16 import compare, MATCHED, DIFFERENT, REQUEST_UNKNOWN, HISTORY_UNKNOWN, BOTH_UNKNOWN, NOT_COMPARABLE, INSUFFICIENT_EVIDENCE

class T16ComparabilityTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='t16-a')
        self.other = get_user_model().objects.create_user(username='t16-b')

    def request(self, text='拆除吊顶50㎡', confirm=True):
        req, draft = create_request(self.actor, text)
        if confirm:
            revise_request(self.actor, req.id, draft.snapshot, confirm=True)
        return req

    def row(self, unit='m2', spec='拆除吊顶'):
        return {'candidate_id': str(uuid.uuid4()), 'status': 'HUMAN_CONFIRMED', 'name': '拆除吊顶',
                'unit': unit, 'specification': spec, 'stage': 'contract', 'unit_price': '12.00',
                'fields': {'name': '拆除吊顶', 'unit_raw': unit, 'specification': spec,
                           'unit_price_raw': '12.00'},
                'field_states': {'name': 'confirmed', 'unit_raw': 'confirmed',
                                 'specification': 'confirmed', 'unit_price_raw': 'confirmed', 'stage': 'confirmed'},
                'context': [{'key': k, 'value': v, 'state': 'confirmed'} for k, v in
                            [('tax_basis', 'included'), ('business_date', '2024-01-01'),
                             ('supply_mode', 'labour'), ('measurement_basis', 'scope')]]}

    def test_matrix_has_real_states_and_no_writes(self):
        req = self.request(); before = (AuditEvent.objects.count(), QuoteDraft.objects.count(), QuoteLine.objects.count())
        with patch('backend.t13.search', return_value=[self.row()]):
            result = compare(self.actor, req.id)
        conditions = result['work_items'][0]['condition_matrices'][0]['conditions']
        states = {c['condition']: c['comparison'] for c in conditions}
        self.assertEqual(states['工程量单位'], MATCHED)
        self.assertEqual(states['规格'], REQUEST_UNKNOWN)
        self.assertEqual(result['evidence_status'], INSUFFICIENT_EVIDENCE)
        self.assertEqual(before, (AuditEvent.objects.count(), QuoteDraft.objects.count(), QuoteLine.objects.count()))

    def test_different_and_history_unknown(self):
        row = self.row(unit='m'); row['context'][0]['state'] = 'needs_review'
        row['fields']['name'] = ''
        with patch('backend.t13.search', return_value=[row]):
            matrix = compare(self.actor, self.request().id)['work_items'][0]['condition_matrices'][0]['conditions']
        self.assertEqual(next(x for x in matrix if x['condition'] == '工程量单位')['comparison'], NOT_COMPARABLE)
        self.assertEqual(next(x for x in matrix if x['condition'] == '工作内容')['comparison'], HISTORY_UNKNOWN)

    def test_both_unknown_and_draft_idor(self):
        with patch('backend.t13.search', return_value=[self.row()]):
            req = self.request('拆除吊顶50㎡')
            matrix = compare(self.actor, req.id)['work_items'][0]['condition_matrices'][0]['conditions']
        self.assertEqual(next(x for x in matrix if x['condition'] == '价格阶段')['comparison'], REQUEST_UNKNOWN)
        with self.assertRaises(ValueError): compare(self.actor, self.request(confirm=False).id)
        with self.assertRaises(Exception): compare(self.other, req.id)

    def test_multi_item_isolated_and_no_candidate(self):
        req = self.request('拆除吊顶50㎡，新建吊顶45㎡')
        with patch('backend.t13.search', side_effect=[[self.row()], []]) as search:
            result = compare(self.actor, req.id)
        self.assertEqual(search.call_count, 2)
        self.assertEqual(len(result['work_items'][0]['condition_matrices']), 1)
        self.assertEqual(result['work_items'][1]['condition_matrices'], [])

    def test_unit_aliases_and_duplicate_candidates_preserved(self):
        rows = [self.row(unit='㎡'), self.row(unit='m2')]
        with patch('backend.t13.search', return_value=rows):
            result = compare(self.actor, self.request().id)
        matrices = result['work_items'][0]['condition_matrices']
        self.assertEqual(len(matrices), 2)
        self.assertEqual([next(c for c in m['conditions'] if c['condition'] == '工程量单位')['comparison'] for m in matrices], [MATCHED, MATCHED])

    def test_unit_conflict_is_not_comparable(self):
        with patch('backend.t13.search', return_value=[self.row(unit='m')]):
            matrix = compare(self.actor, self.request().id)['work_items'][0]['condition_matrices'][0]['conditions']
        self.assertEqual(next(c for c in matrix if c['condition'] == '工程量单位')['comparison'], NOT_COMPARABLE)

    def test_unconfirmed_price_field_is_not_matched(self):
        row = self.row(); row['field_states']['unit_raw'] = 'unknown'
        with patch('backend.t13.search', return_value=[row]):
            matrix = compare(self.actor, self.request().id)['work_items'][0]['condition_matrices'][0]['conditions']
        unit = next(c for c in matrix if c['condition'] == '工程量单位')
        self.assertEqual(unit['history_confirmation'], 'unknown')
        self.assertEqual(unit['comparison'], HISTORY_UNKNOWN)

    def test_http_entry(self):
        req = self.request()
        client = Client(); client.force_login(self.actor)
        with patch('backend.t13.search', return_value=[]):
            response = client.get(f'/requests/{req.id}/historical-cases/?revision=2&comparability=1')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '可比性证据矩阵')
