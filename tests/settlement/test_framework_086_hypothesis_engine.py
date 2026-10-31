import json
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from backend.settlement.rules.framework_086 import RuleNotReady, calculate as formal_calculate
from backend.settlement.rules.framework_086_engine import EnginePolicy, HypothesisBlocked
from backend.settlement.rules.framework_086_engine import calculate as engine_calculate
from backend.settlement.rules.framework_086_hypothesis import calculate_hypothesis


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / 'data' / 'gold' / 'framework-086'


class Framework086HypothesisEngineTests(TestCase):
    def test_metadata_and_zero_base_are_explicitly_non_approved(self):
        result = calculate_hypothesis('0', '0')
        self.assertEqual(result['scenario_id'], 'framework-086-development-hypothesis-v1')
        self.assertEqual(result['status'], 'HYPOTHESIS_ONLY')
        self.assertFalse(result['business_approved'])
        self.assertFalse(result['payment_executable'])
        self.assertEqual(result['watermark'], 'DO_NOT_USE_FOR_PAYMENT')
        self.assertEqual(result['zero_base_policy'], 'HYPOTHESIS_ONLY')
        self.assertEqual(result['T'], Decimal('0.00'))

    def test_all_twelve_whole_band_boundaries(self):
        expected = {
            '9999.99': '0.15', '10000': '0.15', '10000.01': '0.12',
            '19999.99': '0.12', '20000': '0.12', '20000.01': '0.09',
            '49999.99': '0.09', '50000': '0.09', '50000.01': '0.07',
            '99999.99': '0.07', '100000': '0.07', '100000.01': '0.05',
        }
        for base, rate in expected.items():
            self.assertEqual(calculate_hypothesis(base)['band_rate'], Decimal(rate), base)

    def test_replays_all_arithmetic_fixtures_under_test_only_assumptions(self):
        cases = json.loads((DATA / 'reference-cases.json').read_text(encoding='utf-8'))
        arithmetic = [case for case in cases if isinstance(case.get('expected'), dict)]
        self.assertEqual(len(arithmetic), 14)
        for case in arithmetic:
            result = calculate_hypothesis(case['input']['S'], case['input']['D'])
            for result_key, fixture_key in (('P', 'P'), ('M', 'M'),
                                             ('V', 'V'), ('T', 'total')):
                self.assertEqual(str(result[result_key]), case['expected'][fixture_key], case['id'])

    def test_daywork_conversion_accepts_fractional_days(self):
        self.assertEqual(calculate_hypothesis('0', daywork_hours=0)['D'], Decimal('0'))
        self.assertEqual(calculate_hypothesis('0', daywork_hours=4)['D'], Decimal('270.00'))
        self.assertEqual(calculate_hypothesis('0', daywork_hours=8)['D'], Decimal('540.00'))
        self.assertEqual(calculate_hypothesis('0', daywork_hours=16)['D'], Decimal('1080.00'))
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_OVERTIME_POLICY_UNAPPROVED'):
            calculate_hypothesis('0', daywork_hours=8, overtime=True)

    def test_obscured_and_invalid_price_codes_are_blocked_without_filling(self):
        for code in ('3.84', '3.85', '3.86', '3.87', '3.115', '3.145'):
            with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_OBSCURED_PRICE'):
                calculate_hypothesis('1', price_code=code)
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_PRICE_CODE_NOT_PRESENT'):
            calculate_hypothesis('1', price_code='3.100')

    def test_double_overhead_and_period_guards(self):
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_DOUBLE_OVERHEAD'):
            calculate_hypothesis('1', extra_overhead_20_percent=True)
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_OUTSIDE_HYPOTHESIS_PERIOD'):
            calculate_hypothesis('1', on_date='2028-01-01')

    def test_known_hypothesis_discontinuity_is_preserved(self):
        self.assertGreater(calculate_hypothesis('10000')['T'],
                           calculate_hypothesis('10000.01')['T'])

    def test_output_exposes_policy_and_grouping_metadata(self):
        result = calculate_hypothesis('1')
        self.assertEqual(result['band_method'], 'WHOLE_BAND')
        self.assertEqual(result['rounding_mode'], 'ROUND_HALF_UP')
        self.assertEqual(result['rounding_scope'], 'EACH_COMPONENT')
        self.assertEqual(result['daywork_conversion_mode'], 'PROPORTIONAL_HOURS')
        self.assertEqual(result['grouping_policy'], 'EXPLICIT_CALCULATION_GROUP')
        self.assertFalse(result['automatic_merge'])
        self.assertFalse(result['automatic_split'])

    def test_engine_capability_modes_are_not_business_approval(self):
        base = dict(bands=(
            {'lower_exclusive': '0', 'upper_inclusive': '10000', 'rate': '0.15'},
            {'lower_exclusive': '10000', 'upper_inclusive': None, 'rate': '0.12'},
        ), protection_rate=Decimal('0.05'), vat_rate=Decimal('0.09'),
            hours_per_day=Decimal('8'), daily_rate=Decimal('540'), quantum=Decimal('0.01'))
        base.update(rounding_mode='ROUND_HALF_UP', rounding_scope='EACH_COMPONENT',
                    daywork_conversion_mode='PROPORTIONAL_HOURS', protection_fee_mode='ADDITIONAL',
                    measure_fee_mode='ADDITIONAL', vat_fee_mode='ADDITIONAL')
        progressive = EnginePolicy(**base, band_method='PROGRESSIVE')
        self.assertEqual(progressive.band_method, 'PROGRESSIVE')
        half_even_values = dict(base, band_method='WHOLE_BAND', rounding_mode='ROUND_HALF_EVEN')
        half_even = EnginePolicy(**half_even_values)
        final_only_values = dict(base, band_method='WHOLE_BAND', rounding_scope='FINAL_TOTAL_ONLY')
        final_only = EnginePolicy(**final_only_values)
        self.assertEqual(half_even.rounding_mode, 'ROUND_HALF_EVEN')
        self.assertEqual(final_only.rounding_scope, 'FINAL_TOTAL_ONLY')
        for mode in ('DISABLED', 'CEIL_WHOLE_DAY', 'HALF_DAY_INCREMENT'):
            mode_values = dict(base, band_method='WHOLE_BAND', daywork_conversion_mode=mode)
            policy = EnginePolicy(**mode_values)
            with self.subTest(mode=mode):
                if mode == 'DISABLED':
                    with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_DAYWORK_CONVERSION_DISABLED'):
                        engine_calculate('0', policy=policy, daywork_hours=4)
                else:
                    self.assertEqual(policy.daywork_conversion_mode, mode)

    def test_engine_capabilities_execute_with_explicit_policy(self):
        bands = ({'lower_exclusive': '0', 'upper_inclusive': '10000', 'rate': '0.15'},
                 {'lower_exclusive': '10000', 'upper_inclusive': None, 'rate': '0.12'})
        common = dict(bands=bands, protection_rate=Decimal('0.05'), vat_rate=Decimal('0.09'),
                      hours_per_day=Decimal('8'), daily_rate=Decimal('540'), quantum=Decimal('0.01'),
                      rounding_mode='ROUND_HALF_UP', rounding_scope='EACH_COMPONENT',
                      daywork_conversion_mode='PROPORTIONAL_HOURS', protection_fee_mode='ADDITIONAL',
                      measure_fee_mode='ADDITIONAL', vat_fee_mode='ADDITIONAL')
        whole = engine_calculate('15000', policy=EnginePolicy(**common, band_method='WHOLE_BAND'))
        progressive = engine_calculate('15000', policy=EnginePolicy(**common, band_method='PROGRESSIVE'))
        self.assertEqual(whole['M'], Decimal('1800.00'))
        self.assertEqual(progressive['M'], Decimal('2100.00'))

        up = engine_calculate('0.10', policy=EnginePolicy(**common, band_method='WHOLE_BAND'))
        even_values = dict(common, rounding_mode='ROUND_HALF_EVEN')
        even_policy = EnginePolicy(**even_values, band_method='WHOLE_BAND')
        even = engine_calculate('0.10', policy=even_policy)
        self.assertNotEqual(up['P'], even['P'])

        final_values = dict(common, rounding_scope='FINAL_TOTAL_ONLY')
        final_policy = EnginePolicy(**final_values, band_method='WHOLE_BAND')
        component = engine_calculate('1.005', policy=EnginePolicy(**common, band_method='WHOLE_BAND'))
        final = engine_calculate('1.005', policy=final_policy)
        self.assertNotEqual(component['T'], final['T'])

    def test_explicit_daywork_and_fee_modes(self):
        base = dict(bands=({'lower_exclusive': '0', 'upper_inclusive': '10000', 'rate': '0.15'},),
                    protection_rate=Decimal('0.05'), vat_rate=Decimal('0.09'),
                    hours_per_day=Decimal('8'), daily_rate=Decimal('540'), quantum=Decimal('0.01'),
                    band_method='WHOLE_BAND', rounding_mode='ROUND_HALF_UP',
                    rounding_scope='EACH_COMPONENT', protection_fee_mode='ADDITIONAL',
                    measure_fee_mode='ADDITIONAL', vat_fee_mode='ADDITIONAL')
        for mode, expected in (('PROPORTIONAL_HOURS', Decimal('67.5')),
                               ('CEIL_WHOLE_DAY', Decimal('540')),
                               ('HALF_DAY_INCREMENT', Decimal('270'))):
            policy = EnginePolicy(**base, daywork_conversion_mode=mode)
            self.assertEqual(engine_calculate('0', policy=policy, daywork_hours=1)['D'], expected)
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_DAYWORK_CONVERSION_DISABLED'):
            engine_calculate('0', policy=EnginePolicy(**base, daywork_conversion_mode='DISABLED'), daywork_hours=1)
        for field in ('protection_fee_mode', 'measure_fee_mode', 'vat_fee_mode'):
            values = dict(base, daywork_conversion_mode='PROPORTIONAL_HOURS')
            values[field] = 'INCLUDED_NO_EXTRA'
            policy = EnginePolicy(**values)
            result = engine_calculate('100', policy=policy)
            self.assertEqual(result[{'protection_fee_mode': 'P', 'measure_fee_mode': 'M', 'vat_fee_mode': 'V'}[field]], Decimal('0'))

    def test_unknown_modes_and_invalid_policy_fail_closed(self):
        base = dict(bands=({'lower_exclusive': '0', 'upper_inclusive': '10000', 'rate': '0.15'},),
                    protection_rate=Decimal('0.05'), vat_rate=Decimal('0.09'), hours_per_day=Decimal('8'),
                    daily_rate=Decimal('540'), quantum=Decimal('0.01'), band_method='WHOLE_BAND',
                    rounding_mode='ROUND_HALF_UP', rounding_scope='EACH_COMPONENT',
                    daywork_conversion_mode='PROPORTIONAL_HOURS', protection_fee_mode='ADDITIONAL',
                    measure_fee_mode='ADDITIONAL', vat_fee_mode='ADDITIONAL')
        for field, code in (('protection_fee_mode', 'BLOCK_UNSUPPORTED_PROTECTION_FEE_MODE'),
                            ('measure_fee_mode', 'BLOCK_UNSUPPORTED_MEASURE_FEE_MODE'),
                            ('vat_fee_mode', 'BLOCK_UNSUPPORTED_VAT_FEE_MODE')):
            with self.assertRaisesRegex(HypothesisBlocked, code):
                values = dict(base)
                values[field] = 'TYPO'
                engine_calculate('1', policy=EnginePolicy(**values))
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_INVALID_ENGINE_POLICY'):
            invalid_values = dict(base, quantum=Decimal('0'))
            engine_calculate('1', policy=EnginePolicy(**invalid_values))

    def test_ambiguous_and_negative_inputs_are_blocked(self):
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_AMBIGUOUS_DAYWORK_INPUT'):
            calculate_hypothesis('1', '0', daywork_hours=4)
        with self.assertRaisesRegex(HypothesisBlocked, 'BLOCK_NEGATIVE_INPUT_UNAPPROVED'):
            calculate_hypothesis('-1')

    def test_formal_firewall_remains_hard_blocked(self):
        with self.assertRaises(RuleNotReady):
            formal_calculate(S='1', D='0')
        self.assertEqual(calculate_hypothesis('1')['status'], 'HYPOTHESIS_ONLY')

    def test_no_database_write_surface(self):
        result = calculate_hypothesis('207.75', '0')
        self.assertNotIn('model', result)
        self.assertNotIn('write', result)
        self.assertNotIn('approved_at', result)
