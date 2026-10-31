"""In-memory revision packets for the development hypothesis only."""
from copy import deepcopy
import hashlib
import json
import math

from .work_orders_hypothesis import (
    CONFIG_PATH, PRICE_PATH, WorkOrderBlocked, calculate_work_order_hypothesis,
)
from .rules.framework_086_hypothesis import CONFIG_PATH as POLICY_PATH


INPUT_KEYS = (
    'work_order_key', 'revision', 'calculation_group_id', 'agreement_key',
    'work_date', 'lines', 'daywork_hours', 'overtime',
)
ENVELOPE = {
    'status': 'HYPOTHESIS_ONLY', 'readiness': 'HYPOTHESIS_READY',
    'business_approved': False, 'payment_executable': False,
    'watermark': 'DO_NOT_USE_FOR_PAYMENT',
}


def _json_input(value):
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        for entry in value:
            _json_input(entry)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for entry in value.values():
            _json_input(entry)
        return
    raise ValueError('Snapshot requires finite JSON primitives')


def canonical_snapshot_sha256(snapshot):
    """Hash raw JSON input without coercing caller values or key types."""
    _json_input(snapshot)
    encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _previous_packet(packet):
    invalid = 'BLOCK_SUPERSEDES_PACKET_INVALID'
    if type(packet) is not dict or any(
        packet.get(key) != value or type(packet.get(key)) is not type(value)
        for key, value in ENVELOPE.items()
    ):
        raise WorkOrderBlocked(invalid)
    snapshot, digest = packet.get('snapshot'), packet.get('snapshot_sha256')
    if type(snapshot) is not dict or any(key not in snapshot for key in INPUT_KEYS):
        raise WorkOrderBlocked(invalid)
    if type(digest) is not str or len(digest) != 64:
        raise WorkOrderBlocked(invalid)
    try:
        actual = canonical_snapshot_sha256(snapshot)
    except (ValueError, TypeError, RecursionError) as exc:
        raise WorkOrderBlocked(invalid) from exc
    if actual != digest:
        raise WorkOrderBlocked('BLOCK_SUPERSEDES_FINGERPRINT_MISMATCH')
    if type(snapshot['revision']) is not int or snapshot['revision'] < 1:
        raise WorkOrderBlocked(invalid)
    for key in ('work_order_key', 'revision', 'agreement_key', 'calculation_group_id'):
        if type(packet.get(key)) is not type(snapshot[key]) or packet.get(key) != snapshot[key]:
            raise WorkOrderBlocked(invalid)
    if not isinstance(snapshot['work_order_key'], str) or not snapshot['work_order_key']:
        raise WorkOrderBlocked(invalid)
    lines = snapshot['lines']
    if type(lines) is not list or not lines:
        raise WorkOrderBlocked(invalid)
    positions = []
    for line in lines:
        if type(line) is not dict or type(line.get('position')) is not int:
            raise WorkOrderBlocked(invalid)
        positions.append(line['position'])
    if len(set(positions)) != len(positions):
        raise WorkOrderBlocked(invalid)
    if type(packet.get('provenance')) is not dict or type(packet.get('a0_result')) is not dict:
        raise WorkOrderBlocked(invalid)
    for key in ('status', 'business_approved', 'payment_executable', 'watermark'):
        if type(packet['a0_result'].get(key)) is not type(ENVELOPE[key]) or packet['a0_result'].get(key) != ENVELOPE[key]:
            raise WorkOrderBlocked(invalid)
    return snapshot, digest


def _delta(previous, current):
    before = {line['position']: line for line in previous['lines']}
    after = {line['position']: line for line in current['lines']}
    added, removed = sorted(after.keys() - before.keys()), sorted(before.keys() - after.keys())
    changed = sorted(position for position in before.keys() & after.keys()
                     if canonical_snapshot_sha256(before[position]) != canonical_snapshot_sha256(after[position]))
    return {
        'work_date_changed': previous['work_date'] != current['work_date'],
        'daywork_hours_changed': canonical_snapshot_sha256(previous['daywork_hours']) != canonical_snapshot_sha256(current['daywork_hours']),
        'overtime_changed': canonical_snapshot_sha256(previous['overtime']) != canonical_snapshot_sha256(current['overtime']),
        'line_count_changed': len(before) != len(after),
        'line_positions_changed': bool(added or removed),
        'line_content_changed': bool(added or removed or changed),
        'changed_positions': {'added': added, 'removed': removed, 'changed': changed},
    }


def build_work_order_revision_hypothesis(
    work_order_key, revision, calculation_group_id, agreement_key, work_date, lines,
    *, supersedes=None, daywork_hours=None, overtime=False,
):
    if work_order_key is None or work_order_key == '':
        raise WorkOrderBlocked('BLOCK_WORK_ORDER_KEY_REQUIRED')
    if not isinstance(work_order_key, str):
        raise WorkOrderBlocked('BLOCK_INVALID_WORK_ORDER_KEY')
    if type(revision) is not int or revision < 1:
        raise WorkOrderBlocked('BLOCK_INVALID_REVISION')
    previous, prior_digest = None, None
    if revision == 1:
        if supersedes is not None:
            raise WorkOrderBlocked('BLOCK_UNEXPECTED_SUPERSEDES')
    else:
        if supersedes is None:
            raise WorkOrderBlocked('BLOCK_SUPERSEDES_REQUIRED')
        previous, prior_digest = _previous_packet(supersedes)
        if previous['revision'] != revision - 1:
            raise WorkOrderBlocked('BLOCK_REVISION_PREDECESSOR_MISMATCH')
        for key, value, code in (
            ('work_order_key', work_order_key, 'BLOCK_REVISION_WORK_ORDER_KEY_MISMATCH'),
            ('agreement_key', agreement_key, 'BLOCK_REVISION_AGREEMENT_MISMATCH'),
            ('calculation_group_id', calculation_group_id, 'BLOCK_REVISION_CALCULATION_GROUP_MISMATCH'),
        ):
            if previous[key] != value:
                raise WorkOrderBlocked(code)
    snapshot = deepcopy(dict(zip(INPUT_KEYS, (
        work_order_key, revision, calculation_group_id, agreement_key, work_date,
        lines, daywork_hours, overtime,
    ))))
    # Only the new revision is validated/calculated; old results are never replayed.
    a0_result = calculate_work_order_hypothesis(
        calculation_group_id, agreement_key, work_date, deepcopy(lines),
        daywork_hours=daywork_hours, overtime=overtime,
    )
    try:
        digest = canonical_snapshot_sha256(snapshot)
    except (ValueError, TypeError, RecursionError) as exc:
        raise WorkOrderBlocked('BLOCK_INVALID_SNAPSHOT_INPUT') from exc
    provenance = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in (CONFIG_PATH, POLICY_PATH, PRICE_PATH)}
    return {
        **ENVELOPE, 'work_order_key': work_order_key, 'revision': revision,
        'calculation_group_id': calculation_group_id, 'agreement_key': agreement_key,
        'snapshot': snapshot, 'snapshot_sha256': digest,
        'supersedes_snapshot_sha256': prior_digest, 'provenance': provenance,
        'revision_delta': None if previous is None else _delta(previous, snapshot),
        'a0_result': deepcopy(a0_result),
    }
