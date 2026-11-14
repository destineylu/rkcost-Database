"""Recommend measure-fee rates for a quote from comparable real fee samples.

Rules (kept deliberately simple and visible to the user):
- Rates are ratios to 分部分项工程费, the same base as a quote's bill total (Σ 工程量 × 综合单价).
- 安全文明施工费 is a regulated, non-competitive fee whose statutory base is labour + machinery; a quote built from
  综合单价 has no such breakdown, so its ratio to 分部分项 is taken from history and labelled as an estimate.
- Comparable samples: same source workbooks or project folders first, then same category and scale, then same
  category at any scale. Samples from other categories are shown but never used for a recommendation.
- Samples whose measures are zero are listed but not used (measures were then priced elsewhere or not charged);
  with 8 or more usable samples, those outside 1.5 × IQR are flagged as outliers and not used.
- The recommendation is the median; with fewer than MIN_SAMPLES usable samples there is no recommendation.
- Tax is never derived from history: it follows the taxation method. History only shows which methods were used.
"""
import re
import statistics
from decimal import Decimal, ROUND_HALF_UP
from pathlib import PureWindowsPath

from . import fee_samples as fs

MIN_SAMPLES = 3
TARGET_SAMPLES = 6
OUTLIER_MIN = 8          # quartiles of fewer samples are too unstable to call anything an outlier
PERCENT = Decimal('0.01')


def pct(value):
    return None if value is None else (value * 100).quantize(PERCENT, rounding=ROUND_HALF_UP)


def quartiles(values):
    values = sorted(values)
    if len(values) < 4:
        return values[0], values[-1]
    q = statistics.quantiles(values, n=4, method='inclusive')
    return q[0], q[2]


def describe(values):
    if not values:
        return None
    ordered = sorted(values)
    low, high = quartiles(ordered)
    return {'n': len(ordered), 'min': pct(ordered[0]), 'max': pct(ordered[-1]), 'median': pct(statistics.median(ordered)),
            'mean': pct(sum(ordered) / len(ordered)), 'p25': pct(low), 'p75': pct(high)}


def line_profile(quote, result):
    """Category by bill amount, scale, and the source workbooks / project folders the quote's prices come from."""
    weights, shas, folders = {}, set(), set()
    discipline_map = {'demolition': 'demolition', 'decoration': 'decoration', 'hvac': 'hvac', 'electrical': 'electrical'}
    for row in result['rows']:
        data = row['data']
        evidence = data.get('reference_evidence') or {}
        if evidence.get('sha'):
            shas.add(evidence['sha'])
        if data.get('source_sha256'):
            shas.add(data['source_sha256'])
        if evidence.get('project'):
            folders.add(str(evidence['project']).strip())
        line = row['line']
        category = discipline_map.get(line.discipline) or fs.category_of(f"{data.get('name', '')} {data.get('specification', '')}")
        if category == 'other':
            category = fs.category_of(quote.name)
        weight = Decimal(row['amount']) if row['amount'] is not None else Decimal('0')
        weights[category] = weights.get(category, Decimal('0')) + weight
    detected = max(weights, key=weights.get) if weights and max(weights.values()) > 0 else fs.category_of(quote.name)
    if detected == 'other':
        detected = fs.category_of(quote.name)
    return {'category': detected, 'weights': weights, 'shas': shas, 'folders': {f for f in folders if f}}


def visible_samples(user):
    from backend.workbench import document_access
    from .models import FeeSample
    samples = list(FeeSample.objects.filter(duplicate_of__isnull=True).order_by('relative_path'))
    if not document_access.enabled():
        return samples
    policy = document_access.Policy(user)
    if policy.admin:
        return samples
    pairs = {(document_access.canonical_path(o.original_path), o.asset.sha256) for o in policy.occurrences('search')}
    return [s for s in samples if (document_access.canonical_path(s.original_path), s.source_sha256) in pairs]


SUFFIX = re.compile(r'(-?补充协议.*|[（(]?合同价[）)]?|-?合同清单|-?合同预算|-?审核|洽商.*|[（(]审核[）)])$')


def project_key(name):
    return SUFFIX.sub('', fs.clean(name)).replace('融科资讯中心', '')


def exportable(user, samples):
    """Ids of the samples whose source file the user may export (export also requires copy)."""
    from backend.workbench import document_access
    if not document_access.enabled():
        return {s.id for s in samples}
    policy = document_access.Policy(user)
    if policy.admin:
        return {s.id for s in samples}
    pairs = {(document_access.canonical_path(o.original_path), o.asset.sha256) for o in policy.occurrences('export')
             if policy.allows('copy', o)}
    return {s.id for s in samples if (document_access.canonical_path(s.original_path), s.source_sha256) in pairs}


def ratios(sample):
    a = {k: Decimal(v) for k, v in sample.amounts.items()}
    part = a['part']
    out = {'part': part, 'measures': a.get('measures', Decimal('0')) / part,
           'safety': a['safety'] / part if 'safety' in a else None,
           'fees': a['fees'] / part if 'fees' in a else None}
    out['other_measures'] = (a.get('measures', Decimal('0')) - a['safety']) / part if 'safety' in a else None
    return out


def calibrate(quote, result, user=None, category=None):
    """Recommendation, statistics and the sample list behind them for one quote."""
    user = user or quote.owner
    base = Decimal(result['total'])
    profile = line_profile(quote, result)
    chosen = category if category in fs.CATEGORY_LABELS else profile['category']
    band = fs.scale_band(base) if base > 0 else None
    rows = []
    for sample in visible_samples(user):
        r = ratios(sample)
        parts = PureWindowsPath(sample.relative_path).parts
        same_source = sample.source_sha256 in profile['shas'] or any(f in parts for f in profile['folders'])
        same_category = sample.category == chosen
        same_band = band is not None and fs.scale_band(r['part']) == band
        tier = 1 if same_source else 2 if same_category and same_band else 3 if same_category else 4
        rows.append({'sample': sample, 'ratios': r, 'tier': tier, 'same_source': same_source, 'flags': []})
    # Grow the selection tier by tier until there are enough usable samples; never cross categories.
    selection, tier_used = [], 0
    for tier in (1, 2, 3):
        selection += [row for row in rows if row['tier'] == tier]
        tier_used = tier
        usable = {project_key(row['sample'].project) for row in selection if row['ratios']['measures'] > 0}
        if len(usable) >= TARGET_SAMPLES:
            break
    for row in rows:
        if row['ratios']['measures'] == 0:
            row['flags'].append('zero_measures')
    # One project counts once: several bids, or a contract and its change orders, would otherwise outvote other projects.
    # The representative is the most authoritative stage, then the one closest in size to this quote.
    chosen_by_project = {}
    for row in sorted((r for r in selection if 'zero_measures' not in r['flags']),
                      key=lambda r: (fs.STAGE_PRIORITY.get(r['sample'].stage, 9), abs(r['ratios']['part'] - base))):
        chosen_by_project.setdefault(project_key(row['sample'].project), row)
    for row in selection:
        if 'zero_measures' not in row['flags'] and chosen_by_project.get(project_key(row['sample'].project)) is not row:
            row['flags'].append('same_project')
    usable = [row for row in selection if not row['flags']]
    if len(usable) >= OUTLIER_MIN:
        low, high = quartiles([row['ratios']['measures'] for row in usable])
        spread = high - low
        for row in usable:
            if row['ratios']['measures'] < low - spread * Decimal('1.5') or row['ratios']['measures'] > high + spread * Decimal('1.5'):
                row['flags'].append('outlier')
    used = [row for row in usable if 'outlier' not in row['flags']]
    for row in used:
        row['used'] = True
    with_safety = [row for row in used if row['ratios']['safety'] is not None]
    stats = {'measures': describe([row['ratios']['measures'] for row in used]),
             'safety': describe([row['ratios']['safety'] for row in with_safety]),
             'other_measures': describe([row['ratios']['other_measures'] for row in with_safety]),
             'fees_legacy': describe([row['ratios']['fees'] for row in selection if row['ratios']['fees'] is not None])}
    projects = {row['sample'].project for row in used}
    recommended, warnings = None, []
    if len(used) >= MIN_SAMPLES:
        if len(with_safety) >= MIN_SAMPLES:
            recommended = {'safety_rate': stats['safety']['median'], 'other_measures_rate': stats['other_measures']['median']}
        else:
            recommended = {'safety_rate': None, 'other_measures_rate': stats['measures']['median']}
            warnings.append('可比样本中单列安全文明施工费的不足3个，措施费按整体比例推荐，未拆分安全文明施工费。')
        recommended['measures_rate'] = (recommended['safety_rate'] or Decimal('0')) + recommended['other_measures_rate']
    else:
        warnings.append(f'同类别可用历史样本仅 {len(used)} 个（少于 {MIN_SAMPLES} 个），不推荐措施费率；请人工核定或按系统默认费率估算。')
    if len(used) >= 8 and tier_used <= 2:
        credibility, reason = 'high', '同类别、同规模（或同源）样本充足'
    elif len(used) >= 5:
        credibility, reason = 'medium', '同类别样本可用，但规模跨度较大' if tier_used == 3 else '同类别样本数量一般'
    elif recommended:
        credibility, reason = 'low', '可用样本较少，仅供参考'
    else:
        credibility, reason = 'none', '缺少可靠历史样本'
    if stats['measures'] and stats['measures']['p75'] - stats['measures']['p25'] > 10:
        warnings.append('样本措施费比例离散较大（四分位距超过10个百分点），建议结合施工条件（夜间施工、成品保护、垃圾外运等）调整。')
    legacy = [row for row in selection if row['ratios']['fees'] is not None]
    tax_counts = {}
    for row in used:
        tax_counts[row['sample'].tax_method] = tax_counts.get(row['sample'].tax_method, 0) + 1
    rows.sort(key=lambda row: (row['tier'], 'used' not in row, -row['ratios']['part']))
    return {'category': chosen, 'category_label': fs.CATEGORY_LABELS[chosen], 'detected_category': profile['category'],
            'scale_band': band, 'scale_label': fs.SCALE_LABELS.get(band, '尚无清单金额'), 'base': base,
            'tier_used': tier_used, 'samples': rows, 'used_count': len(used), 'project_count': len(projects),
            'same_source_count': sum(1 for row in rows if row['same_source']), 'stats': stats,
            'recommended': recommended, 'credibility': credibility, 'credibility_reason': reason,
            'credibility_label': {'high': '高', 'medium': '中', 'low': '低', 'none': '无'}[credibility],
            'warnings': warnings, 'legacy_fee_samples': len(legacy), 'selection_count': len(selection),
            'tax_counts': [(fs.TAX_LABELS.get(code, code), n) for code, n in sorted(tax_counts.items(), key=lambda kv: -kv[1])]}


TIER_LABELS = {1: '同源', 2: '同类同规模', 3: '同类', 4: '其他类别'}
FLAG_LABELS = {'zero_measures': '措施费为0，不参与', 'outlier': '离群，不参与', 'same_project': '同一项目其他报价，不重复计入'}


def sample_rows(calibration, limit=None):
    """Plain rows for templates and the Excel basis sheet."""
    out = []
    for row in calibration['samples'][:limit]:
        s, r = row['sample'], row['ratios']
        out.append({'id': str(s.id), 'project': s.project, 'category': fs.CATEGORY_LABELS.get(s.category, s.category),
                    'stage': fs.STAGE_LABELS.get(s.stage, s.stage), 'year': s.business_year or '',
                    'part': format(r['part'], '.2f'), 'measures_pct': pct(r['measures']),
                    'safety_pct': pct(r['safety']), 'other_pct': pct(r['other_measures']), 'fees_pct': pct(r['fees']),
                    'tax': fs.TAX_LABELS.get(s.tax_method, s.tax_method), 'tier': TIER_LABELS[row['tier']],
                    'used': bool(row.get('used')), 'flags': [FLAG_LABELS[f] for f in row['flags']],
                    'file': PureWindowsPath(s.relative_path).name, 'path': s.relative_path, 'sheet': s.sheet,
                    'row': (s.cells.get('measures') or s.cells.get('part') or {}).get('row', s.header_row),
                    'sha256': s.source_sha256})
    return out
