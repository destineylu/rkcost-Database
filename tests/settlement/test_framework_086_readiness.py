import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from unittest import TestCase

from backend.settlement.rules.framework_086 import RuleNotReady, calculate, rule_readiness


ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / 'data' / 'gold' / 'framework-086' / 'reference-cases.json'


class Framework086ReadinessTests(TestCase):
    def test_real_candidate_is_not_ready_with_stable_blockers(self):
        result = rule_readiness()
        self.assertEqual(result['status'], 'NOT_READY')
        self.assertFalse(result['executable'])
        blocker_codes = {blocker['code'] for blocker in result['blockers']}
        for code in ('RULE_NOT_APPROVED', 'AGREEMENT_AUTHORITY_UNCONFIRMED',
                     'DAYWORK_HOURS_UNRESOLVED', 'BAND_METHOD_UNRESOLVED',
                     'ZERO_BASE_POLICY_UNRESOLVED', 'ROUNDING_POLICY_UNRESOLVED',
                     'FEE_PRECEDENCE_UNRESOLVED', 'PRICE_TABLE_INCOMPLETE',
                     'BUSINESS_APPROVER_UNASSIGNED'):
            self.assertIn(code, blocker_codes)

    def test_formal_calculate_always_hard_fails(self):
        for inputs in ({'S': '1', 'D': '0'}, {'S': '9999.99', 'D': '0'},
                       {'S': '10000.01', 'D': '0'}, {'hours': 8}):
            with self.assertRaises(RuleNotReady) as error:
                calculate(**inputs)
            self.assertNotIn('total', error.exception.readiness)
            self.assertNotIn('estimate', error.exception.readiness)
            self.assertNotIn('minimum', error.exception.readiness)
            self.assertNotIn('recommended', error.exception.readiness)

    def test_all_candidate_fixtures_replay_under_test_only_assumptions(self):
        cases = json.loads(CASES.read_text(encoding='utf-8'))
        arithmetic_cases = [case for case in cases if isinstance(case.get('expected'), dict)]
        self.assertEqual(len(arithmetic_cases), 14)
        for case in arithmetic_cases:
            self.assertFalse(case['business_approved'])
            self.assertIn('whole-band', case['assumption'])
            self.assertIn('ROUND_HALF_UP', case['assumption'])
            data = case['input']
            s, d = Decimal(data['S']), Decimal(data['D'])
            rate = Decimal(case['expected']['rate'])
            cents = Decimal('0.01')
            p = (s * Decimal('0.05')).quantize(cents, rounding=ROUND_HALF_UP)
            m = ((s + d) * rate).quantize(cents, rounding=ROUND_HALF_UP)
            v = ((s + d + p + m) * Decimal('0.09')).quantize(cents, rounding=ROUND_HALF_UP)
            self.assertEqual(str(p), case['expected']['P'], case['id'])
            self.assertEqual(str(m), case['expected']['M'], case['id'])
            self.assertEqual(str(v), case['expected']['V'], case['id'])
            self.assertEqual(str(s + d + p + m + v), case['expected']['total'], case['id'])

    def test_missing_price_and_skipped_number_are_preserved(self):
        result = rule_readiness()
        self.assertEqual(result['missing_price_codes'], ['3.84', '3.85', '3.86', '3.87', '3.115', '3.145'])
        self.assertNotIn('3.100', result['missing_price_codes'])
        self.assertNotIn('3.100', [item.get('code') for item in result['business_review']])
        self.assertTrue(result['fee_inclusion']['double_overhead_rejected'])

    def test_candidate_formula_metadata_is_not_approval(self):
        result = rule_readiness()
        self.assertTrue(result['candidate_rules']['candidate_only'])
        self.assertFalse(result['candidate_rules']['business_approved'])
        self.assertFalse(result['candidate_rules']['executable'])

    def test_negative_fixtures_are_explicitly_blocked(self):
        cases = json.loads(CASES.read_text(encoding='utf-8'))
        inputs_by_case = {
            'F-N01': ({'hours': 8}, 'BLOCK_DAYWORK_CONVERSION'),
            'F-N02': ({'missing_price': True}, 'BLOCK_MISSING_PRICE'),
            'F-N03': ({'extra_overhead': True}, 'BLOCK_DOUBLE_OVERHEAD'),
            'F-N04': ({'in_scope': False}, 'BLOCK_OUT_OF_SCOPE'),
            'F-N05': ({'zero_base': True}, 'BLOCK_ZERO_BASE'),
            'F-N06': ({'obscured_price': True}, 'BLOCK_OBSCURED_PRICE'),
        }
        negative_cases = [case for case in cases if str(case.get('id', '')).startswith('F-N')]
        self.assertEqual({case['id'] for case in negative_cases}, set(inputs_by_case))
        for case in negative_cases:
            kwargs, expected_code = inputs_by_case[case['id']]
            self.assertEqual(case['expected'], expected_code)
            with self.assertRaises(RuleNotReady) as error:
                calculate(**kwargs)
            self.assertIn(expected_code, error.exception.codes)

    def test_candidate_threshold_fixture_consistency(self):
        cases = json.loads(CASES.read_text(encoding='utf-8'))
        threshold_cases = [case for case in cases if str(case.get('id', '')).startswith('F-B')]
        self.assertEqual(len(threshold_cases), 12)
        expected_points = {'9999.99', '10000', '10000.01', '19999.99', '20000', '20000.01',
                           '49999.99', '50000', '50000.01', '99999.99', '100000', '100000.01'}
        self.assertEqual({case['input']['S'] for case in threshold_cases}, expected_points)
        self.assertTrue(all(case['business_approved'] is False for case in threshold_cases))
        self.assertTrue(all(case['production_outcome'] == 'BLOCK_RULE_APPROVAL' for case in threshold_cases))

    def test_band_boundaries_are_candidate_only(self):
        result = rule_readiness()
        self.assertEqual(len(result['candidate_rules']['band_candidates']), 5)
        self.assertFalse(result['candidate_rules']['business_approved'])
