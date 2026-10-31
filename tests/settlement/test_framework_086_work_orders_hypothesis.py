from decimal import Decimal
from unittest.mock import patch
from django.test.utils import CaptureQueriesContext
from django.db import connection
from unittest import TestCase

from backend.settlement.work_orders_hypothesis import WorkOrderBlocked, calculate_work_order_hypothesis
from backend.settlement.rules.framework_086_hypothesis import HypothesisBlocked, calculate_hypothesis


class WorkOrderHypothesisTests(TestCase):
    def line(self, **changes):
        row = {'position': 1, 'price_code': '1.1', 'quantity_raw': '2.5',
               'unit_raw': 'm²', 'measurement_evidence_ref': {'source': 'caller-ref'}}
        row.update(changes)
        return row

    def valid(self, work_date='2026-10-01', **changes):
        return calculate_work_order_hypothesis('group-1', 'RK-F-GC-2026-086', work_date,
                                               [self.line(**changes)])

    def test_valid_exact_code_work_order_and_decimal_s(self):
        result = self.valid()
        self.assertEqual(result['status'], 'HYPOTHESIS_ONLY')
        self.assertFalse(result['business_approved'])
        self.assertFalse(result['payment_executable'])
        self.assertEqual(result['S'], Decimal('97.350'))
        self.assertEqual(result['lines'][0]['line_amount'], Decimal('97.350'))
        for key in ('approved_amount', 'payable_amount', 'settlement_amount', 'confirmed_amount', 'recommended_payment'):
            self.assertNotIn(key, result)

    def test_identity_date_and_group_guards(self):
        for kwargs, code in (({'calculation_group_id': ''}, 'BLOCK_CALCULATION_GROUP_REQUIRED'),
                             ({'agreement_key': 'wrong'}, 'BLOCK_AGREEMENT_KEY_MISMATCH'),
                             ({'work_date': '2028-01-01'}, 'BLOCK_OUTSIDE_HYPOTHESIS_PERIOD')):
            args = {'calculation_group_id': 'g', 'agreement_key': 'RK-F-GC-2026-086', 'work_date': '2026-10-01'}
            args.update(kwargs)
            with self.assertRaisesRegex(WorkOrderBlocked, code):
                calculate_work_order_hypothesis(**args, lines=[self.line()])

    def test_quantity_guards(self):
        for value, code in ((None, 'BLOCK_QUANTITY_REQUIRED'), (1.0, 'BLOCK_INVALID_QUANTITY'),
                            (True, 'BLOCK_INVALID_QUANTITY'), ('1e2', 'BLOCK_INVALID_QUANTITY'),
                            ('-1', 'BLOCK_NEGATIVE_QUANTITY')):
            with self.assertRaisesRegex(WorkOrderBlocked, code):
                self.valid(quantity_raw=value)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_ZERO_QUANTITY_REASON_REQUIRED'):
            self.valid(quantity_raw='0')
        self.assertEqual(self.valid(quantity_raw='0', zero_reason='not applicable')['S'], Decimal('0'))

    def test_line_structure_and_unit_guards(self):
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_MEASUREMENT_EVIDENCE_REQUIRED'):
            self.valid(measurement_evidence_ref=None)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_DUPLICATE_POSITION'):
            calculate_work_order_hypothesis('g', 'RK-F-GC-2026-086', '2026-10-01',
                                            [self.line(), self.line(position=1, price_code='1.2')])
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_INVALID_POSITION'):
            self.valid(position=None)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_INVALID_POSITION'):
            self.valid(position=True)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_UNIT_MISMATCH'):
            self.valid(unit_raw='m')

    def test_price_code_guards(self):
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_PRICE_CODE_REQUIRED'):
            self.valid(price_code=None)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_INVALID_PRICE_CODE'):
            self.valid(price_code=1.1)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_INVALID_PRICE_CODE'):
            self.valid(price_code=True)
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_PRICE_CODE_NOT_FOUND'):
            self.valid(price_code='1.1 ')
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_PRICE_CODE_NOT_FOUND'):
            self.valid(price_code='does-not-exist')
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_PRICE_CODE_NOT_PRESENT'):
            self.valid(price_code='3.100')
        for code in ('3.84', '3.85', '3.86', '3.87', '3.115', '3.145'):
            with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_OBSCURED_PRICE'):
                self.valid(price_code=code)

    def test_daywork_is_delegated_and_overtime_remains_blocked(self):
        result = calculate_work_order_hypothesis('g', 'RK-F-GC-2026-086', '2026-10-01',
                                                 [self.line(quantity_raw='0', zero_reason='none')], daywork_hours=4)
        self.assertEqual(result['hypothesis_result']['D'], Decimal('270.00'))
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_OVERTIME_POLICY_UNAPPROVED'):
            calculate_work_order_hypothesis('g', 'RK-F-GC-2026-086', '2026-10-01',
                                            [self.line(quantity_raw='0', zero_reason='none')], daywork_hours=4,
                                            overtime=True)

    def test_date_policy_is_delegated_to_t17_wrapper(self):
        with patch('backend.settlement.work_orders_hypothesis.calculate_hypothesis',
                   wraps=calculate_hypothesis) as delegated:
            self.valid()
        self.assertEqual(delegated.call_args.kwargs['on_date'], '2026-10-01')
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_OUTSIDE_HYPOTHESIS_PERIOD'):
            self.valid(work_date='2028-01-01')
        # The wrapper owns the agreement-period decision; T18 performs no local range check.
        with patch('backend.settlement.work_orders_hypothesis.calculate_hypothesis',
                   side_effect=HypothesisBlocked('BLOCK_OUTSIDE_HYPOTHESIS_PERIOD')):
            with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_OUTSIDE_HYPOTHESIS_PERIOD'):
                self.valid()

    def test_invalid_iso_date(self):
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_INVALID_WORK_DATE'):
            self.valid(work_date='2026-2-1')

    def test_missing_position_is_required(self):
        row = self.line()
        del row['position']
        with self.assertRaisesRegex(WorkOrderBlocked, 'BLOCK_POSITION_REQUIRED'):
            calculate_work_order_hypothesis('g', 'RK-F-GC-2026-086', '2026-10-01', [row])

    def test_normal_call_uses_zero_database_queries(self):
        with CaptureQueriesContext(connection) as queries:
            self.valid()
        self.assertEqual(len(queries), 0)

    def test_no_automatic_merge_or_split(self):
        first = self.valid()
        second = calculate_work_order_hypothesis('group-2', 'RK-F-GC-2026-086', '2026-10-01', [self.line()])
        self.assertNotEqual(first['calculation_group_id'], second['calculation_group_id'])
        self.assertFalse(first['automatic_merge'])
        self.assertFalse(first['automatic_split'])

