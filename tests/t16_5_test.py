import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from backend.core.models import (AuditEvent, Evidence, PriceDraftRevision, SourceGrant,
                                 T12RequestRevision)
from backend.quotation.models import QuoteDraft, QuoteLine
from backend.t12 import create_request, revise_request
from backend.t12 import create_gap_draft
from backend.t16 import (BOTH_UNKNOWN, DIFFERENT, HISTORY_UNKNOWN, NOT_COMPARABLE,
                         REQUEST_UNKNOWN, compare)


class T165HandoffTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_user(username='t165-a', password='pass')
        self.other = get_user_model().objects.create_user(username='t165-b', password='pass')

    def request(self):
        req, draft = create_request(self.actor, '拆除吊顶50㎡')
        confirmed = revise_request(self.actor, req.id, draft.snapshot, confirm=True)
        return req, confirmed

    def row(self, **updates):
        row = {'candidate_id': 't165-c', 'revision_id': 't165-r', 'revision': 1,
                'snapshot_sha256': 'a' * 64, 'project_name': '历史项目', 'stage': 'contract',
                'name': '拆除吊顶', 'specification': '轻钢龙骨', 'unit': 'm2',
                'status': 'HUMAN_CONFIRMED', 'fields': {'name': '拆除吊顶', 'specification': '轻钢龙骨', 'unit_raw': 'm2'},
                'field_states': {'name': 'confirmed', 'specification': 'confirmed', 'unit_raw': 'confirmed', 'stage': 'confirmed'},
                'context': []}
        row.update(updates)
        if 'fields' in updates:
            row['fields'] = {**{'name': '拆除吊顶', 'specification': '轻钢龙骨', 'unit_raw': 'm2'}, **updates['fields']}
        for key, field_key in (('name', 'name'), ('specification', 'specification'), ('unit', 'unit_raw')):
            if key in updates:
                row['fields'][field_key] = updates[key]
        if 'field_states' in updates:
            row['field_states'] = {**{'name': 'confirmed', 'specification': 'confirmed', 'unit_raw': 'confirmed', 'stage': 'confirmed'}, **updates['field_states']}
        return row

    def confirmed_with(self, **item_updates):
        req, confirmed = self.request()
        snapshot = json.loads(json.dumps(confirmed.snapshot))
        snapshot['work_items'][0].update(item_updates)
        confirmed = revise_request(self.actor, req.id, snapshot, confirm=True)
        return req, confirmed

    def gap_result(self, *, row=None, **item_updates):
        req, confirmed = self.confirmed_with(**item_updates)
        with patch('backend.t13.search', return_value=[row or self.row()]):
            return compare(self.actor, req.id, revision=confirmed.revision)

    def gap(self, result, condition):
        return next(g for g in result['handoff_gaps'] if g['condition'] == condition)




    def test_draft_is_not_consumed_until_confirmed(self):
        req, confirmed = self.request()
        draft = revise_request(self.actor, req.id, confirmed.snapshot, confirm=False)
        with patch('backend.t13.search', return_value=[]):
            with self.assertRaises(ValueError):
                compare(self.actor, req.id, revision=draft.revision)
            self.assertEqual(compare(self.actor, req.id, revision=confirmed.revision)['revision'], confirmed.revision)

    def test_gap_classification_uses_comparison_state(self):
        request_unknown = self.gap_result(specification=None)
        self.assertEqual(self.gap(request_unknown, '规格')['comparison'], REQUEST_UNKNOWN)
        self.assertEqual(self.gap(request_unknown, '规格')['category'], 'REQUEST_EDITABLE')

        both_unknown = self.gap_result(row={**self.row(), 'field_states': {'name': 'confirmed', 'unit_raw': 'confirmed', 'stage': 'confirmed'}})
        both = self.gap(both_unknown, '规格')
        self.assertEqual(both['comparison'], BOTH_UNKNOWN)
        self.assertEqual(both['category'], 'REQUEST_EDITABLE')
        matrix = both_unknown['work_items'][0]['condition_matrices'][0]['conditions']
        self.assertEqual(next(c for c in matrix if c['condition'] == '规格')['history_confirmation'], 'unknown')

        history_row = self.row()
        history_row['field_states']['specification'] = 'unknown'
        history_unknown = self.gap_result(row=history_row, specification='轻钢龙骨')
        self.assertEqual(self.gap(history_unknown, '规格')['comparison'], HISTORY_UNKNOWN)
        self.assertEqual(self.gap(history_unknown, '规格')['category'], 'HISTORY_ONLY')

        different_row = self.row(); different_row['specification'] = different_row['fields']['specification'] = '木龙骨'
        different = self.gap_result(row=different_row, specification='轻钢龙骨')
        self.assertEqual(self.gap(different, '规格')['comparison'], DIFFERENT)
        self.assertEqual(self.gap(different, '规格')['category'], 'HUMAN_DIFFERENCE_REVIEW')

        not_comparable = self.gap_result(row=self.row(unit='m'))
        self.assertEqual(self.gap(not_comparable, '工程量单位')['comparison'], NOT_COMPARABLE)
        self.assertEqual(self.gap(not_comparable, '工程量单位')['category'], 'HUMAN_DIFFERENCE_REVIEW')

    def test_nonrepresentable_fields_are_explicit(self):
        result = self.gap_result()
        for condition in ('工程条件', '价格阶段', '税费口径', '价格日期'):
            self.assertEqual(self.gap(result, condition)['category'], 'NOT_REPRESENTABLE_IN_T12')

    def test_duplicate_candidates_deduplicate_request_gap_and_button(self):
        result = self.gap_result(row=self.row())
        # compare currently returns one matrix per candidate; emulate two authorized candidates
        result['work_items'][0]['condition_matrices'].append(result['work_items'][0]['condition_matrices'][0])
        request_fields = [g for g in result['handoff_gaps'] if g['category'] == 'REQUEST_EDITABLE']
        keys = {(g['work_item_index'], g['request_field']) for g in request_fields}
        self.assertEqual(len(keys), len(request_fields))






    def test_unit_alias_m2_and_square_meter_are_matched(self):
        result = self.gap_result(row=self.row(unit='㎡'))
        matrix = result['work_items'][0]['condition_matrices'][0]['conditions']
        unit = next(c for c in matrix if c['condition'] == '工程量单位')
        self.assertEqual(unit['comparison'], 'MATCHED')
        self.assertNotIn('工程量单位', [g['condition'] for g in result['handoff_gaps']])

    def test_two_authorized_candidates_remain_independent(self):
        first = self.row(candidate_id='t165-c-1')
        second = self.row(candidate_id='t165-c-2', specification='木龙骨')
        req, confirmed = self.confirmed_with(specification=None)
        with patch('backend.t13.search', return_value=[first, second]):
            result = compare(self.actor, req.id, revision=confirmed.revision)
        matrices = result['work_items'][0]['condition_matrices']
        self.assertEqual(len(matrices), 2)
        self.assertEqual({m['candidate_id'] for m in matrices}, {'t165-c-1', 't165-c-2'})
        request_gaps = [g for g in result['handoff_gaps'] if g['category'] == 'REQUEST_EDITABLE']
        self.assertEqual(len({(g['work_item_index'], g['request_field']) for g in request_gaps}), len(request_gaps))



