from copy import deepcopy
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext

from backend.settlement import work_order_packets_hypothesis as packets
from backend.settlement import settlement_preview_hypothesis as preview
from backend.settlement.work_orders_hypothesis import WorkOrderBlocked


class SettlementPreviewHypothesisTests(TestCase):
    def line(self, **changes):
        row = {'position': 1, 'price_code': '1.1', 'quantity_raw': '2.500',
               'unit_raw': 'm²', 'measurement_evidence_ref': {'source': 'caller-ref'},
               'zero_reason': 'caller text'}
        row.update(changes)
        return row

    def packet(self, **changes):
        args = dict(work_order_key='WO-A', revision=1, calculation_group_id='group-1',
                    agreement_key='RK-F-GC-2026-086', work_date='2026-10-01',
                    lines=[self.line()])
        args.update(changes)
        return packets.build_work_order_revision_hypothesis(**args)

    def build(self, packet=None):
        return preview.build_settlement_preview_hypothesis(self.packet() if packet is None else packet)

    def assert_blocked(self, code, packet):
        with self.assertRaises(WorkOrderBlocked) as caught:
            self.build(packet)
        self.assertEqual(caught.exception.code, code)

    def test_preview_and_indicator_chain(self):
        result = self.build()
        settlement = result['settlement_preview']
        candidate = result['cost_indicator_candidate']
        self.assertEqual(settlement['work_order_key'], 'WO-A')
        self.assertEqual(settlement['revision'], 1)
        self.assertEqual(settlement['work_date'], '2026-10-01')
        self.assertEqual(settlement['line_count'], 1)
        self.assertEqual(settlement['source_packet_sha256'], self.packet()['snapshot_sha256'])
        self.assertEqual(settlement['readiness'], 'HYPOTHESIS_SETTLEMENT_PREVIEW')
        self.assertEqual(candidate['status'], 'INDICATOR_CANDIDATE_ONLY')
        self.assertFalse(candidate['reference_eligible'])
        self.assertFalse(candidate['business_approved'])
        self.assertFalse(candidate['human_confirmed'])
        self.assertEqual(candidate['indicator_readiness'], 'NOT_REFERENCE_READY')
        self.assertTrue(candidate['indicator_candidate_id'].startswith('wic-'))

    def test_preview_reuses_raw_literals_and_a0_values(self):
        packet = self.packet()
        result = self.build(packet)
        line = result['settlement_preview']['lines'][0]
        source = packet['snapshot']['lines'][0]
        a0 = packet['a0_result']['lines'][0]
        for key in ('position', 'price_code', 'quantity_raw', 'unit_raw', 'measurement_evidence_ref'):
            self.assertEqual(line[key], source[key])
        self.assertEqual(line['unit_price_raw'], a0['unit_price_raw'])
        self.assertEqual(line['line_amount'], a0['line_amount'])
        self.assertEqual(result['settlement_preview']['hypothesis_calculation'], packet['a0_result']['hypothesis_result'])
        indicator = result['cost_indicator_candidate']['indicator_line_candidates'][0]
        self.assertEqual(indicator['quantity_literal'], source['quantity_raw'])
        self.assertEqual(indicator['unit_literal'], source['unit_raw'])
        self.assertEqual(indicator['unit_price_literal'], a0['unit_price_raw'])
        self.assertEqual(indicator['line_amount_hypothesis'], a0['line_amount'])

    def test_decimal_canonicalization_is_exact_string(self):
        result = self.build()
        canonical = result['settlement_preview']['preview_snapshot']
        self.assertEqual(canonical['lines'][0]['line_amount'], '97.35000')
        self.assertEqual(canonical['hypothesis_calculation']['T'], '127.33000')
        self.assertEqual(result['settlement_preview']['preview_sha256'],
                         preview.canonical_preview_sha256(canonical))

    def test_a1_packet_tampering_and_missing_fields(self):
        packet = self.packet()
        packet['snapshot']['lines'][0]['quantity_raw'] = '3'
        self.assert_blocked('BLOCK_WORK_ORDER_PACKET_FINGERPRINT_MISMATCH', packet)
        packet = self.packet()
        packet['snapshot_sha256'] = '0' * 64
        self.assert_blocked('BLOCK_WORK_ORDER_PACKET_FINGERPRINT_MISMATCH', packet)
        for key, value in (('status', 'APPROVED'), ('readiness', 'READY_FOR_PAYMENT'),
                           ('business_approved', True), ('payment_executable', True),
                           ('watermark', 'PAY'), ('a0_result', None)):
            with self.subTest(key=key):
                packet = self.packet()
                packet[key] = value
                self.assert_blocked('BLOCK_WORK_ORDER_PACKET_INVALID', packet)

    def test_missing_a0_line_or_aggregate_is_invalid(self):
        packet = self.packet()
        packet['a0_result'].pop('lines')
        self.assert_blocked('BLOCK_WORK_ORDER_PACKET_INVALID', packet)
        packet = self.packet()
        packet['a0_result'].pop('hypothesis_result')
        self.assert_blocked('BLOCK_WORK_ORDER_PACKET_INVALID', packet)

    def test_a2_does_not_recalculate_or_lookup_prices(self):
        packet = self.packet()
        with patch('backend.settlement.settlement_preview_hypothesis.calculate_hypothesis', create=True) as calc:
            with patch('backend.settlement.settlement_preview_hypothesis.calculate_work_order_hypothesis', create=True) as a0:
                with patch('backend.settlement.settlement_preview_hypothesis._price_facts', create=True) as facts:
                    self.build(packet)
        calc.assert_not_called()
        a0.assert_not_called()
        facts.assert_not_called()

    def test_indicator_blockers_and_semantic_fields_are_explicit(self):
        candidate = self.build()['cost_indicator_candidate']
        self.assertEqual(candidate['semantic_fields'], {
            'project_type': None, 'location': None, 'process_notes': None,
            'applicability_conditions': None,
        })
        for blocker in ('PROJECT_TYPE_MISSING', 'LOCATION_MISSING', 'PROCESS_NOTES_MISSING',
                        'APPLICABILITY_CONDITIONS_MISSING', 'RULE_NOT_BUSINESS_APPROVED',
                        'PRICE_NOT_BUSINESS_APPROVED', 'HUMAN_REVIEW_REQUIRED'):
            self.assertIn(blocker, candidate['indicator_blockers'])

    def test_candidate_determinism(self):
        first, second = self.build(), self.build()
        self.assertEqual(first['settlement_preview']['preview_sha256'], second['settlement_preview']['preview_sha256'])
        self.assertEqual(first['cost_indicator_candidate']['candidate_sha256'],
                         second['cost_indicator_candidate']['candidate_sha256'])
        self.assertEqual(first['cost_indicator_candidate']['indicator_candidate_id'],
                         second['cost_indicator_candidate']['indicator_candidate_id'])

    def test_mutation_isolation(self):
        packet = self.packet()
        original = deepcopy(packet)
        result = self.build(packet)
        result['settlement_preview']['lines'][0]['quantity_raw'] = '99'
        result['cost_indicator_candidate']['indicator_line_candidates'][0]['unit_literal'] = 'item'
        self.assertEqual(packet, original)
        self.assertNotEqual(result['settlement_preview']['lines'][0]['quantity_raw'], packet['snapshot']['lines'][0]['quantity_raw'])
        self.assertNotEqual(result['cost_indicator_candidate']['indicator_line_candidates'][0]['unit_literal'], packet['snapshot']['lines'][0]['unit_raw'])

    def test_recursive_payment_and_reference_firewalls(self):
        result = self.build()
        forbidden = {'payable_amount', 'approved_amount', 'confirmed_amount',
                     'recommended_payment', 'payment_due', 'settlement_amount'}
        def walk(value):
            if isinstance(value, dict):
                self.assertFalse(forbidden & set(value))
                self.assertNotIn(True, [value.get('reference_eligible') is True])
                self.assertFalse(value.get('business_approved') is True)
                for child in value.values():
                    walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)
        walk(result)
        for value in result['settlement_preview'].values():
            if isinstance(value, str):
                self.assertNotIn(value, ('APPROVED', 'PAYMENT_READY', 'REFERENCE_READY'))
        self.assertEqual(result['settlement_preview']['status'], 'HYPOTHESIS_ONLY')
        self.assertEqual(result['cost_indicator_candidate']['status'], 'INDICATOR_CANDIDATE_ONLY')

    def test_provenance_is_carried_without_approval_meaning(self):
        packet = self.packet()
        candidate = self.build(packet)['cost_indicator_candidate']
        self.assertEqual(candidate['source_packet_sha256'], packet['snapshot_sha256'])
        self.assertEqual(candidate['rule_provenance'], packet['provenance'])
        self.assertEqual(candidate['price_fact_provenance'], packet['provenance']['price-facts.json'])

    def test_zero_db_queries(self):
        with CaptureQueriesContext(connection) as queries:
            self.build()
        self.assertEqual(len(queries), 0)

    def test_same_packet_does_not_contain_new_time_or_path_fields(self):
        result = self.build()
        text = json.dumps(result, default=str)
        self.assertNotIn('timestamp', text)
        self.assertNotIn('temp', text.lower())
        self.assertNotIn('F:\\', text)
