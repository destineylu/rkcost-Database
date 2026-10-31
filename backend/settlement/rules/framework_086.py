"""Readiness gate for the Framework 086 candidate rules.

This module deliberately exposes candidate metadata only.  It never creates
approved rules, settlement drafts, prices, or payable totals.
"""
import csv
import json
from hashlib import sha256
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = ROOT / 'data' / 'gold' / 'framework-086'
RULE_PATH = DATA_ROOT / 'rules-candidate.json'
CONFLICT_PATH = DATA_ROOT / 'conflict-review.csv'
PRICE_PATH = DATA_ROOT / 'price-facts.json'
REVIEW_PATH = ROOT / 'docs' / 'data' / 'business-review-03.csv'


class RuleNotReady(RuntimeError):
    """Raised whenever an unapproved rule is used for formal calculation."""

    code = 'RULE_NOT_READY'

    def __init__(self, readiness):
        self.readiness = readiness
        self.blockers = readiness['blockers']
        self.codes = [blocker['code'] for blocker in self.blockers]
        super().__init__('RULE_NOT_READY: ' + ','.join(self.codes))


def _read_json(path):
    with path.open(encoding='utf-8') as stream:
        return json.load(stream)


def _read_source(path, kind):
    raw = path.read_bytes()
    text = raw.decode('utf-8-sig')
    data = json.loads(text) if kind == 'json' else list(csv.DictReader(text.splitlines()))
    return data, {'path': str(path), 'sha256': sha256(raw).hexdigest()}


def _candidate_rules(rules):
    return {
        'formula_candidates': rules.get('formula_candidates', []),
        'band_candidates': rules.get('band_candidates', []),
        'candidate_only': True,
        'status': 'CANDIDATE_ONLY',
        'business_approved': False,
        'executable': False,
    }


def rule_readiness():
    """Return deterministic readiness metadata without producing an amount."""
    rules, rule_source = _read_source(RULE_PATH, 'json')
    conflicts, conflict_source = _read_source(CONFLICT_PATH, 'csv')
    facts, price_source = _read_source(PRICE_PATH, 'json')
    review, review_source = _read_source(REVIEW_PATH, 'csv')
    _, fixture_source = _read_source(DATA_ROOT / 'reference-cases.json', 'json')
    if not isinstance(rules, dict) or not isinstance(facts, list) or not all(isinstance(f, dict) for f in facts):
        raise ValueError('RULE_DEFINITION_INVALID')
    by_id = {row.get('id'): row for row in conflicts}
    codes = []

    if rules.get('approved') is not True or rules.get('executable_for_payment') is not True:
        codes.append('RULE_NOT_APPROVED')
    if by_id.get('F05', {}).get('status', 'open') != 'resolved':
        codes.append('AGREEMENT_AUTHORITY_UNCONFIRMED')
    if by_id.get('F01', {}).get('status', 'open') != 'resolved' or rules.get('daywork_hours_conflict'):
        codes.append('DAYWORK_HOURS_UNRESOLVED')
    if rules.get('band_method_approved') is not True or by_id.get('F02', {}).get('status', 'open') != 'resolved':
        codes.append('BAND_METHOD_UNRESOLVED')
    if rules.get('zero_base_policy') is None:
        codes.append('ZERO_BASE_POLICY_UNRESOLVED')
    if rules.get('rounding_policy') is None:
        codes.append('ROUNDING_POLICY_UNRESOLVED')
    if by_id.get('F03', {}).get('status', 'open') != 'resolved':
        codes.append('FEE_PRECEDENCE_UNRESOLVED')
    missing = [str(code) for code in ('3.84', '3.85', '3.86', '3.87', '3.115', '3.145')
               if not next((f for f in facts if str(f.get('code', '')) == code), {}).get('unit_price_raw')]
    if by_id.get('F04', {}).get('status', 'open') != 'resolved' or missing:
        codes.append('PRICE_TABLE_INCOMPLETE')
    if by_id.get('G01', {}).get('status', 'open') != 'resolved':
        codes.append('BUSINESS_APPROVER_UNASSIGNED')
    # Source flags alone cannot approve execution. T17-B must validate actual
    # decision evidence/approvers; no executable implementation exists here.
    if not codes:
        codes.append('APPROVED_EXECUTION_NOT_IMPLEMENTED')
    issue_by_code = {
        'RULE_NOT_APPROVED': 'G01', 'AGREEMENT_AUTHORITY_UNCONFIRMED': 'F05',
        'DAYWORK_HOURS_UNRESOLVED': 'F01', 'BAND_METHOD_UNRESOLVED': 'F02',
        'ZERO_BASE_POLICY_UNRESOLVED': 'F02', 'ROUNDING_POLICY_UNRESOLVED': 'F02',
        'FEE_PRECEDENCE_UNRESOLVED': 'F03', 'PRICE_TABLE_INCOMPLETE': 'F04',
        'BUSINESS_APPROVER_UNASSIGNED': 'G01',
    }
    blockers = []
    for code in dict.fromkeys(codes):
        issue = issue_by_code.get(code)
        row = by_id.get(issue, {})
        blockers.append({'code': code, 'issue_id': issue,
                         'required_decision': row.get('required_decision'),
                         'evidence': row.get('evidence')})
    evidence = []
    for key in ('identity_evidence', 'band_evidence', 'unit_overhead_evidence'):
        evidence.extend(rules.get(key, []))
    return {
        'agreement': 'framework-086',
        'rule_version': rules.get('rule_id'),
        'status': 'NOT_READY',
        'executable': False,
        'blockers': blockers,
        'candidate_rules': _candidate_rules(rules),
        'evidence': evidence,
        'source_integrity': [rule_source, conflict_source, price_source, review_source, fixture_source],
        'business_review': [row for row in review if row.get('id') in by_id],
        'missing_price_codes': missing,
        'fee_inclusion': {
            'unit_overhead_20_percent': rules.get('unit_overhead_20_percent'),
            'double_overhead_rejected': True,
        },
    }


def calculate(**inputs):
    """Formal calculation entry point, intentionally hard-blocked in T17-A."""
    readiness = rule_readiness()
    input_blockers = []
    if 'hours' in inputs:
        input_blockers.append('BLOCK_DAYWORK_CONVERSION')
    if inputs.get('missing_price') is True:
        input_blockers.append('BLOCK_MISSING_PRICE')
    if inputs.get('extra_overhead') is True:
        input_blockers.append('BLOCK_DOUBLE_OVERHEAD')
    if inputs.get('in_scope') is False:
        input_blockers.append('BLOCK_OUT_OF_SCOPE')
    if inputs.get('zero_base') is True:
        input_blockers.append('BLOCK_ZERO_BASE')
    if inputs.get('obscured_price') is True:
        input_blockers.append('BLOCK_OBSCURED_PRICE')
    readiness['blockers'].extend({'code': code, 'issue_id': None,
                                   'required_decision': None, 'evidence': None}
                                  for code in input_blockers)
    raise RuleNotReady(readiness)
