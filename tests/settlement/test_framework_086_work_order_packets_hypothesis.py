from copy import deepcopy
import hashlib
import json
from unittest import TestCase
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from backend.settlement import work_order_packets_hypothesis as packets
from backend.settlement.rules.framework_086_hypothesis import calculate_hypothesis
from backend.settlement.work_orders_hypothesis import (
    OBSCURED, WorkOrderBlocked, calculate_work_order_hypothesis,
)


class WorkOrderPacketHypothesisTests(TestCase):
    def line(self, **changes):
        row = {'position': 1, 'price_code': '1.1', 'quantity_raw': '2.500',
               'unit_raw': 'm²', 'measurement_evidence_ref': {'source': 'caller-ref'},
               'zero_reason': 'caller text'}
        row.update(changes)
        return row

    def build(self, **changes):
        args = dict(work_order_key=' WO-A ', revision=1, calculation_group_id='group-1',
                    agreement_key='RK-F-GC-2026-086', work_date='2026-10-01',
                    lines=[self.line()])
        args.update(changes)
        return packets.build_work_order_revision_hypothesis(**args)

    def next(self, base=None, **changes):
        return self.build(revision=2, supersedes=self.build() if base is None else base, **changes)

    def blocked(self, code, **changes):
        with self.assertRaises(WorkOrderBlocked) as caught:
            self.build(**changes)
        self.assertEqual(caught.exception.code, code)

    def test_revision_one_raw_snapshot_and_firewall(self):
        result = self.build()
        self.assertEqual(result['work_order_key'], ' WO-A ')
        self.assertEqual(result['snapshot']['lines'], [self.line()])
        self.assertEqual(result['snapshot']['lines'][0]['quantity_raw'], '2.500')
        self.assertIsNone(result['supersedes_snapshot_sha256'])
        self.assertIsNone(result['revision_delta'])
        self.assertEqual(result['readiness'], 'HYPOTHESIS_READY')
        for envelope in (result, result['a0_result']):
            self.assertEqual(envelope['status'], 'HYPOTHESIS_ONLY')
            self.assertIs(envelope['business_approved'], False)
            self.assertIs(envelope['payment_executable'], False)
            self.assertEqual(envelope['watermark'], 'DO_NOT_USE_FOR_PAYMENT')
        forbidden = {'approved_amount', 'payable_amount', 'settlement_amount',
                     'confirmed_amount', 'recommended_payment'}
        def check_keys(value):
            if isinstance(value, dict):
                self.assertFalse(forbidden & value.keys())
                for child in value.values():
                    check_keys(child)
            elif isinstance(value, list):
                for child in value:
                    check_keys(child)
        check_keys(result)

    def test_work_order_key_required_and_type(self):
        for value in (None, ''):
            with self.subTest(value=value):
                self.blocked('BLOCK_WORK_ORDER_KEY_REQUIRED', work_order_key=value)
        for value in (True, 1, 1.1):
            with self.subTest(value=value):
                self.blocked('BLOCK_INVALID_WORK_ORDER_KEY', work_order_key=value)

    def test_invalid_revisions(self):
        for revision in (-1, 0, True, 1.0, '1', None):
            with self.subTest(revision=revision):
                self.blocked('BLOCK_INVALID_REVISION', revision=revision)

    def test_revision_one_rejects_supersedes(self):
        self.blocked('BLOCK_UNEXPECTED_SUPERSEDES', supersedes=self.build())

    def test_revision_two_requires_supersedes(self):
        self.blocked('BLOCK_SUPERSEDES_REQUIRED', revision=2)

    def test_revision_one_to_two_and_three(self):
        first = self.build()
        second = self.next(first)
        third = self.build(revision=3, supersedes=second)
        self.assertEqual(second['supersedes_snapshot_sha256'], first['snapshot_sha256'])
        self.assertEqual(third['supersedes_snapshot_sha256'], second['snapshot_sha256'])
        self.assertEqual(second['revision_delta']['changed_positions'],
                         {'added': [], 'removed': [], 'changed': []})
        self.assertEqual(first, self.build())

    def test_skipped_and_same_revision_blocked(self):
        self.blocked('BLOCK_REVISION_PREDECESSOR_MISMATCH', revision=3, supersedes=self.build())
        self.blocked('BLOCK_REVISION_PREDECESSOR_MISMATCH', revision=2, supersedes=self.next())

    def test_chain_work_order_identity(self):
        self.blocked('BLOCK_REVISION_WORK_ORDER_KEY_MISMATCH', revision=2,
                     supersedes=self.build(), work_order_key='WO-A')

    def test_chain_agreement_identity(self):
        self.blocked('BLOCK_REVISION_AGREEMENT_MISMATCH', revision=2,
                     supersedes=self.build(), agreement_key='other')

    def test_chain_calculation_group_identity(self):
        self.blocked('BLOCK_REVISION_CALCULATION_GROUP_MISMATCH', revision=2,
                     supersedes=self.build(), calculation_group_id='other')

    def test_same_input_and_key_order_canonical_digest(self):
        row = self.line()
        reverse = dict(reversed(list(row.items())))
        reverse['measurement_evidence_ref'] = {'b': 'B', 'a': 'A'}
        row['measurement_evidence_ref'] = {'a': 'A', 'b': 'B'}
        first = self.build(lines=[row])
        self.assertEqual(first['snapshot_sha256'], self.build(lines=[reverse])['snapshot_sha256'])
        expected = hashlib.sha256(json.dumps(first['snapshot'], ensure_ascii=False,
            sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()
        self.assertEqual(first['snapshot_sha256'], expected)

    def test_raw_content_changes_digest(self):
        self.assertNotEqual(self.build()['snapshot_sha256'],
                            self.build(lines=[self.line(quantity_raw='2.5')])['snapshot_sha256'])

    def test_tampered_snapshot_blocked(self):
        prior = self.build()
        prior['snapshot']['lines'][0]['quantity_raw'] = '3'
        self.blocked('BLOCK_SUPERSEDES_FINGERPRINT_MISMATCH', revision=2, supersedes=prior)

    def test_tampered_digest_blocked(self):
        prior = self.build()
        prior['snapshot_sha256'] = '0' * 64
        self.blocked('BLOCK_SUPERSEDES_FINGERPRINT_MISMATCH', revision=2, supersedes=prior)

    def test_invalid_previous_envelope_and_incomplete_packet(self):
        for key, value in (('status', 'APPROVED'), ('business_approved', True),
                           ('payment_executable', True), ('watermark', 'PAY'),
                           ('business_approved', 0), ('snapshot', None),
                           ('snapshot_sha256', None), ('revision', 99), ('a0_result', None)):
            with self.subTest(key=key, value=value):
                prior = self.build()
                prior[key] = value
                self.blocked('BLOCK_SUPERSEDES_PACKET_INVALID', revision=2, supersedes=prior)
        self.blocked('BLOCK_SUPERSEDES_PACKET_INVALID', revision=2, supersedes=object())
        self.blocked('BLOCK_SUPERSEDES_PACKET_INVALID', revision=2, supersedes={})

    def test_quantity_delta(self):
        result = self.next(lines=[self.line(quantity_raw='3')])
        self.assertEqual(result['revision_delta']['changed_positions']['changed'], [1])
        self.assertTrue(result['revision_delta']['line_content_changed'])

    def test_price_code_delta(self):
        facts = json.loads(packets.PRICE_PATH.read_text(encoding='utf-8'))
        fact = next(row for row in facts if row['code'] != '1.1' and row['code'] not in OBSCURED
                    and row.get('unit_price_raw') and row['unit_raw'] == self.line()['unit_raw'])
        result = self.next(lines=[self.line(price_code=fact['code'])])
        self.assertEqual(result['revision_delta']['changed_positions']['changed'], [1])

    def test_unit_delta_using_real_different_unit_price(self):
        facts = json.loads(packets.PRICE_PATH.read_text(encoding='utf-8'))
        fact = next(row for row in facts if row['code'] not in OBSCURED and row.get('unit_price_raw')
                    and row.get('unit_raw') and row['unit_raw'] != self.line()['unit_raw'])
        result = self.next(lines=[self.line(price_code=fact['code'], unit_raw=fact['unit_raw'])])
        self.assertEqual(result['revision_delta']['changed_positions']['changed'], [1])
        self.assertEqual(result['snapshot']['lines'][0]['unit_raw'], fact['unit_raw'])

    def test_evidence_reference_delta(self):
        result = self.next(lines=[self.line(measurement_evidence_ref={'source': 'other-ref'})])
        self.assertEqual(result['revision_delta']['changed_positions']['changed'], [1])

    def test_added_line_delta(self):
        result = self.next(lines=[self.line(), self.line(position=7)])
        self.assertEqual(result['revision_delta']['changed_positions'],
                         {'added': [7], 'removed': [], 'changed': []})
        self.assertTrue(result['revision_delta']['line_count_changed'])
        self.assertTrue(result['revision_delta']['line_positions_changed'])

    def test_removed_line_delta(self):
        prior = self.build(lines=[self.line(), self.line(position=7)])
        result = self.next(prior)
        self.assertEqual(result['revision_delta']['changed_positions'],
                         {'added': [], 'removed': [7], 'changed': []})

    def test_exact_positions_no_fuzzy_matching_and_sorted_delta(self):
        prior = self.build(lines=[self.line(position=9), self.line(position=2)])
        result = self.next(prior, lines=[self.line(position=7), self.line(position=3)])
        self.assertEqual(result['revision_delta']['changed_positions'],
                         {'added': [3, 7], 'removed': [2, 9], 'changed': []})

    def test_cross_date_revision_delegated_once_to_real_a0_and_t17(self):
        prior = self.build()
        with patch.object(packets, 'calculate_work_order_hypothesis', wraps=calculate_work_order_hypothesis) as a0:
            with patch('backend.settlement.work_orders_hypothesis.calculate_hypothesis',
                       wraps=calculate_hypothesis) as t17:
                result = self.next(prior, work_date='2026-11-01')
        a0.assert_called_once()
        t17.assert_called_once()
        self.assertEqual(t17.call_args.kwargs['on_date'], '2026-11-01')
        self.assertTrue(result['revision_delta']['work_date_changed'])
        self.assertEqual(prior['snapshot']['work_date'], '2026-10-01')

    def test_outside_period_revision_propagates_t17_blocker(self):
        prior = self.build()
        with patch.object(packets, 'calculate_work_order_hypothesis', wraps=calculate_work_order_hypothesis) as a0:
            with patch('backend.settlement.work_orders_hypothesis.calculate_hypothesis',
                       wraps=calculate_hypothesis) as t17:
                self.blocked('BLOCK_OUTSIDE_HYPOTHESIS_PERIOD', revision=2,
                             supersedes=prior, work_date='2028-01-01')
        a0.assert_called_once()
        t17.assert_called_once()
        self.assertEqual(t17.call_args.kwargs['on_date'], '2028-01-01')

    def test_a0_called_once_with_all_raw_arguments(self):
        lines = [self.line()]
        with patch.object(packets, 'calculate_work_order_hypothesis', wraps=calculate_work_order_hypothesis) as a0:
            result = self.build(lines=lines, daywork_hours=4)
        a0.assert_called_once_with('group-1', 'RK-F-GC-2026-086', '2026-10-01', lines,
                                   daywork_hours=4, overtime=False)
        self.assertEqual(result['snapshot']['lines'], lines)
        self.assertTrue(all('quantity_decimal' not in row for row in lines))

    def test_a0_blockers_propagate_with_original_code_and_position(self):
        for field, value, code in (
            ('price_code', 1.1, 'BLOCK_INVALID_PRICE_CODE'),
            ('quantity_raw', None, 'BLOCK_QUANTITY_REQUIRED'),
            ('unit_raw', 'm', 'BLOCK_UNIT_MISMATCH'),
            ('price_code', '3.84', 'BLOCK_OBSCURED_PRICE'),
        ):
            with self.subTest(code=code):
                with self.assertRaises(WorkOrderBlocked) as caught:
                    self.build(lines=[self.line(**{field: value})])
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.position, 1)
        self.blocked('BLOCK_OVERTIME_POLICY_UNAPPROVED', overtime=True)
        self.blocked('BLOCK_AGREEMENT_KEY_MISMATCH', agreement_key='other')

    def test_daywork_delta(self):
        result = self.next(daywork_hours=4)
        self.assertTrue(result['revision_delta']['daywork_hours_changed'])
        self.assertFalse(result['revision_delta']['overtime_changed'])

    def test_caller_and_a0_result_mutations_do_not_change_snapshot(self):
        lines = [self.line()]
        result = self.build(lines=lines)
        original = deepcopy(result['snapshot'])
        lines[0]['measurement_evidence_ref']['source'] = 'caller changed'
        result['a0_result']['lines'][0]['measurement_evidence_ref']['source'] = 'result changed'
        self.assertEqual(result['snapshot'], original)
        copy = deepcopy(result['snapshot'])
        copy['lines'][0]['quantity_raw'] = '9'
        self.assertNotEqual(packets.canonical_snapshot_sha256(copy), result['snapshot_sha256'])
        self.assertEqual(packets.canonical_snapshot_sha256(result['snapshot']), result['snapshot_sha256'])

    def test_provenance_is_actual_file_sha256_not_authority(self):
        result = self.build()
        expected = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                    for path in (packets.CONFIG_PATH, packets.POLICY_PATH, packets.PRICE_PATH)}
        self.assertEqual(result['provenance'], expected)

    def test_revision_one_and_two_zero_queries(self):
        with CaptureQueriesContext(connection) as queries:
            prior = self.build()
        self.assertEqual(len(queries), 0)
        with CaptureQueriesContext(connection) as queries:
            self.next(prior)
        self.assertEqual(len(queries), 0)

    def test_non_json_extra_input_is_rejected_without_coercion(self):
        self.blocked('BLOCK_INVALID_SNAPSHOT_INPUT', lines=[self.line(extra=object())])

    def test_old_revision_not_recalculated_or_modified(self):
        prior = self.build()
        before = deepcopy(prior)
        with patch.object(packets, 'calculate_work_order_hypothesis', wraps=calculate_work_order_hypothesis) as a0:
            self.next(prior, lines=[self.line(quantity_raw='4')])
        a0.assert_called_once()
        self.assertEqual(prior, before)
