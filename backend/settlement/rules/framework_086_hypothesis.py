"""Hypothesis-only Framework 086 wrapper; never a formal payment path."""
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from .framework_086_engine import EnginePolicy, HypothesisBlocked, calculate as engine_calculate

ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = ROOT / 'data' / 'gold' / 'framework-086' / 'development-hypothesis-v1.json'


def load_hypothesis():
    with CONFIG_PATH.open(encoding='utf-8') as stream:
        return json.load(stream)


def _policy(config):
    fees = config['fees']
    daywork = config['daywork']
    return EnginePolicy(
        tuple(config['bands']), Decimal(fees['protection_rate']),
        Decimal(fees['vat_rate']), Decimal(daywork['hours_per_day']),
        Decimal(daywork['daily_rate']), Decimal(fees['money_quantum']),
        config['band_method'], config['rounding_mode'], config['rounding_scope'],
        config['daywork_conversion_mode'], config['protection_fee_mode'],
        config['measure_fee_mode'], config['vat_fee_mode'],
    )


def calculate_hypothesis(S, D=None, *, daywork_hours=None, overtime=False,
                         extra_overhead_20_percent=False, price_code=None,
                         on_date=None):
    config = load_hypothesis()
    if D is not None and daywork_hours is not None:
        raise HypothesisBlocked('BLOCK_AMBIGUOUS_DAYWORK_INPUT')
    if price_code in config['blocked_price_codes']:
        raise HypothesisBlocked('BLOCK_OBSCURED_PRICE')
    if price_code == '3.100':
        raise HypothesisBlocked('BLOCK_PRICE_CODE_NOT_PRESENT')
    if on_date is not None:
        current = date.fromisoformat(str(on_date))
        if not (date.fromisoformat(config['agreement']['effective_from']) <= current <=
                date.fromisoformat(config['agreement']['effective_to'])):
            raise HypothesisBlocked('BLOCK_OUTSIDE_HYPOTHESIS_PERIOD')
    result = engine_calculate(S, Decimal('0') if D is None else D,
                              policy=_policy(config), daywork_hours=daywork_hours,
                              overtime=overtime,
                              extra_overhead_20_percent=extra_overhead_20_percent)
    result.update({
        'scenario_id': config['scenario_id'], 'status': config['status'],
        'business_approved': config['business_approved'],
        'payment_executable': config['payment_executable'],
        'watermark': config['watermark'],
        'zero_base_policy': 'HYPOTHESIS_ONLY',
        'agreement_identity_status': config['agreement']['agreement_identity_status'],
        'band_method': config['band_method'],
        'rounding_mode': config['rounding_mode'],
        'rounding_scope': config['rounding_scope'],
        'daywork_conversion_mode': config['daywork_conversion_mode'],
        'protection_fee_mode': config['protection_fee_mode'],
        'measure_fee_mode': config['measure_fee_mode'],
        'vat_fee_mode': config['vat_fee_mode'],
        'grouping_policy': config['grouping_policy'],
        'automatic_merge': False,
        'automatic_split': False,
    })
    return result


__all__ = ['HypothesisBlocked', 'calculate_hypothesis', 'load_hypothesis']
