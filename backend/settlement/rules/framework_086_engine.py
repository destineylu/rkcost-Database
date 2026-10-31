"""Pure Decimal arithmetic for the Framework 086 development hypothesis."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_EVEN, ROUND_HALF_UP


class HypothesisBlocked(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class EnginePolicy:
    bands: tuple
    protection_rate: Decimal
    vat_rate: Decimal
    hours_per_day: Decimal
    daily_rate: Decimal
    quantum: Decimal
    band_method: str
    rounding_mode: str
    rounding_scope: str
    daywork_conversion_mode: str
    protection_fee_mode: str
    measure_fee_mode: str
    vat_fee_mode: str


ROUNDING_MODES = {
    'ROUND_HALF_UP': ROUND_HALF_UP,
    'ROUND_HALF_EVEN': ROUND_HALF_EVEN,
}


def _rounding(policy):
    try:
        return ROUNDING_MODES[policy.rounding_mode]
    except KeyError as exc:
        raise HypothesisBlocked('BLOCK_UNSUPPORTED_ROUNDING_POLICY') from exc


def _validate_policy(policy):
    try:
        numeric = (policy.quantum, policy.hours_per_day, policy.daily_rate,
                   policy.protection_rate, policy.vat_rate)
        if any(value <= 0 for value in (policy.quantum, policy.hours_per_day)):
            raise ValueError
        if any(value < 0 for value in numeric[2:]):
            raise ValueError
        if policy.band_method not in {'WHOLE_BAND', 'PROGRESSIVE'}:
            raise HypothesisBlocked('BLOCK_UNSUPPORTED_BAND_METHOD')
        _rounding(policy)
        if policy.rounding_scope not in {'EACH_COMPONENT', 'FINAL_TOTAL_ONLY'}:
            raise HypothesisBlocked('BLOCK_UNSUPPORTED_ROUNDING_SCOPE')
        if policy.daywork_conversion_mode not in {
                'PROPORTIONAL_HOURS', 'DISABLED', 'CEIL_WHOLE_DAY', 'HALF_DAY_INCREMENT'}:
            raise HypothesisBlocked('BLOCK_UNSUPPORTED_DAYWORK_POLICY')
        for mode, code in ((policy.protection_fee_mode, 'BLOCK_UNSUPPORTED_PROTECTION_FEE_MODE'),
                           (policy.measure_fee_mode, 'BLOCK_UNSUPPORTED_MEASURE_FEE_MODE'),
                           (policy.vat_fee_mode, 'BLOCK_UNSUPPORTED_VAT_FEE_MODE')):
            if mode not in {'ADDITIONAL', 'INCLUDED_NO_EXTRA'}:
                raise HypothesisBlocked(code)
    except HypothesisBlocked:
        raise
    except (AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        raise HypothesisBlocked('BLOCK_INVALID_ENGINE_POLICY') from exc


def _money(value, policy):
    return Decimal(value).quantize(policy.quantum, rounding=_rounding(policy))


def band_rate(base, bands):
    base = Decimal(base)
    for band in bands:
        lower = Decimal(band['lower_exclusive'])
        upper = band.get('upper_inclusive')
        if base > lower and (upper is None or base <= Decimal(upper)):
            return Decimal(band['rate'])
    raise HypothesisBlocked('BLOCK_INVALID_BASE')


def _progressive_rate_amount(base, bands):
    remaining = Decimal(base)
    total = Decimal('0')
    previous = Decimal('0')
    for band in bands:
        upper = band.get('upper_inclusive')
        ceiling = remaining if upper is None else min(remaining, Decimal(upper))
        segment = max(Decimal('0'), ceiling - previous)
        total += segment * Decimal(band['rate'])
        previous = Decimal(upper) if upper is not None else remaining
        if ceiling >= remaining:
            break
    return total


def _daywork_amount(hours, policy):
    if policy.daywork_conversion_mode == 'DISABLED':
        raise HypothesisBlocked('BLOCK_DAYWORK_CONVERSION_DISABLED')
    raw_days = Decimal(hours) / policy.hours_per_day
    if policy.daywork_conversion_mode == 'PROPORTIONAL_HOURS':
        days = raw_days
    elif policy.daywork_conversion_mode == 'CEIL_WHOLE_DAY':
        days = raw_days.to_integral_value(rounding=ROUND_CEILING)
    elif policy.daywork_conversion_mode == 'HALF_DAY_INCREMENT':
        days = (raw_days * 2).to_integral_value(rounding=ROUND_CEILING) / Decimal('2')
    else:
        raise HypothesisBlocked('BLOCK_UNSUPPORTED_DAYWORK_POLICY')
    return days * policy.daily_rate


def calculate(S, D=Decimal('0'), *, policy, daywork_hours=None,
              overtime=False, extra_overhead_20_percent=False):
    _validate_policy(policy)
    S, D = Decimal(S), Decimal(D)
    if S < 0 or D < 0 or (daywork_hours is not None and Decimal(daywork_hours) < 0):
        raise HypothesisBlocked('BLOCK_NEGATIVE_INPUT_UNAPPROVED')
    if daywork_hours is not None and D != Decimal('0'):
        raise HypothesisBlocked('BLOCK_AMBIGUOUS_DAYWORK_INPUT')
    if overtime:
        raise HypothesisBlocked('BLOCK_OVERTIME_POLICY_UNAPPROVED')
    if extra_overhead_20_percent:
        raise HypothesisBlocked('BLOCK_DOUBLE_OVERHEAD')
    if daywork_hours is not None:
        D = _daywork_amount(daywork_hours, policy)
    base = S + D
    if policy.band_method == 'WHOLE_BAND':
        rate = Decimal('0') if base == 0 else band_rate(base, policy.bands)
        measure = base * rate
    elif policy.band_method == 'PROGRESSIVE':
        rate = band_rate(base, policy.bands) if base else Decimal('0')
        measure = _progressive_rate_amount(base, policy.bands)
    protection = (S * policy.protection_rate if policy.protection_fee_mode == 'ADDITIONAL'
                  else Decimal('0'))
    measure = (measure if policy.measure_fee_mode == 'ADDITIONAL' else Decimal('0'))
    P, M = protection, measure
    if policy.vat_fee_mode == 'ADDITIONAL':
        V = (base + P + M) * policy.vat_rate
    else:
        V = Decimal('0')
    if policy.rounding_scope == 'EACH_COMPONENT':
        P, M, V = _money(P, policy), _money(M, policy), _money(V, policy)
        total = S + D + P + M + V
    elif policy.rounding_scope == 'FINAL_TOTAL_ONLY':
        total = _money(S + D + P + M + V, policy)
    else:
        raise HypothesisBlocked('BLOCK_UNSUPPORTED_ROUNDING_SCOPE')
    return {
        'S': S, 'D': D, 'P': P, 'B': base, 'band_rate': rate,
        'M': M, 'V': V, 'T': total,
    }
