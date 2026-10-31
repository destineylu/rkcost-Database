"""Small read-only keyword query over current human-confirmed real observations."""
import re
import uuid
from pathlib import PurePosixPath
from zoneinfo import ZoneInfo
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils import timezone
from backend.core.models import PriceDraftRevision
from backend.core.validation import canonical_digest
from backend.catalog.policy import fresh_actor
from backend.ingestion.storage import IngestionError
from backend.workbench.services import authorized_revision
from .access import visible_candidates
from .drafts import checked_snapshot
from .mapping import FIELDS, NUMERIC, decimal_capacity
from .real_loop import CORE_FIELDS, REVIEW_FIELDS, check_baseline, position


CONTEXT = ('currency', 'tax_basis', 'supply_mode', 'measurement_basis', 'business_date')
INSUFFICIENT = '当前已确认历史样本不足，暂不形成价格区间。'


def query_terms(text):
    if not isinstance(text, str) or len(text) > 200 or '\x00' in text:
        raise IngestionError('history_query_invalid')
    terms = list(dict.fromkeys(text.split()))
    if len(terms) > 8:
        raise IngestionError('history_query_invalid')
    return terms


def confirmed_records(actor, *, revision_ids=None, authority=None):
    """Never fall back to an older confirmation or read another environment."""
    if settings.WORKBENCH_MODE != 'registry':
        raise IngestionError('history_query_real_only')
    if authority is None:
        from .batch_authority import BatchAuthority
        authority=BatchAuthority(actor)
    actor=authority.actor
    if not actor:
        raise IngestionError('history_query_unavailable')
    wanted=None if revision_ids is None else {str(v) for v in revision_ids}
    if wanted is not None and not wanted:return []
    drafts=PriceDraftRevision.objects.filter(next_revision__isnull=True)
    if wanted is not None:
        # Load all heads for matched candidate keys, retaining ambiguous-head rejection.
        drafts=drafts.filter(candidate_key__in=PriceDraftRevision.objects.filter(pk__in=wanted).values('candidate_key'))
    heads = {}
    for draft in drafts.select_related('actor'):
        heads.setdefault((str(draft.occurrence_id), draft.candidate_key), []).append(draft)
    result = []
    candidate_ids=None if wanted is None else {key[1] for key in heads}
    snapshots={};metas=[];association_ids=[]
    for versions in heads.values():
        if len(versions)!=1:continue
        draft=versions[0]
        if wanted is not None and str(draft.id) not in wanted:continue
        try:
            snapshot=checked_snapshot(draft);meta=snapshot.get('real_review')
            if not meta or meta['status']!='HUMAN_CONFIRMED':continue
            old=meta['baseline']
            if not isinstance(old['proofs'],dict) or not isinstance(old['heads'],dict):continue
            for key in [*old['proofs'],*old['heads']]:uuid.UUID(key)
            snapshots[str(draft.id)]=snapshot;metas.append(meta);association_ids.append(draft.association_id)
        except (IngestionError,ValidationError,KeyError,TypeError,ValueError,AttributeError):continue
    for entry in visible_candidates(actor,candidate_ids=candidate_ids,authority=authority,
            review_metas=metas,association_ids=association_ids):
        packet = entry['packet']
        versions = heads.get((packet['occurrence_id'], packet['id']), [])
        if len(versions) != 1 or packet['text_kind'] != 'original_saved_excel_cells':
            continue
        draft = versions[0]
        if wanted is not None and str(draft.id) not in wanted:continue
        try:
            snapshot = snapshots.get(str(draft.id))
            if snapshot is None:continue
            meta = snapshot.get('real_review')
            if (not meta or meta['status'] != 'HUMAN_CONFIRMED' or meta['actor_kind'] != 'human'
                    or draft.request.get('operation') != 'human_review'
                    or draft.request_sha256 != canonical_digest(draft.request)
                    or draft.actor_id != meta['assigned_actor_id']
                    or snapshot['origin'] != packet
                    or not all(meta['fields'][k]['state'] == 'confirmed' for k in CORE_FIELDS)):
                continue
            authority.authorized_revision(draft.association_id)
            proofs = {str(p.id): p for p in authority.check_baseline(entry,meta)}
            fields = meta['fields']
            contract = meta['baseline']['contract']
            # A row-level human attribution is not a global contract-authority approval.
            if (contract['id'] != packet['association']['contract_id']
                    or fields['project_contract']['value'] != contract['name']
                    or fields['source_file']['value'] != entry['proof'].occurrence.original_path
                    or not entry['proof'].occurrence.original_path.replace('\\', '/').startswith('融科/')):
                continue
            valid = True
            for key, item in fields.items():
                if item['state'] != 'confirmed':
                    continue
                proof = proofs.get(item['evidence_id'])
                native = next((f for f in packet['fields'] if f['key'] == key), None)
                expected = native['locator'] if native else proof.locator if proof else None
                if (not proof or item['locator'] != expected
                        or (native and item['evidence_id'] != native['evidence_id'])
                        or (key in NUMERIC and decimal_capacity(item['value'])['state'] != 'fits_28_10')
                        or (key in CORE_FIELDS and not item['value'].strip())):
                    valid = False
                    break
            if not valid:
                continue
        except (IngestionError, ValidationError, KeyError, TypeError, ValueError):
            continue
        confirmed = {k: v for k, v in fields.items() if v['state'] == 'confirmed'}
        scope = confirmed.get('zone_candidate', {}).get('value')
        profession = PurePosixPath(fields['source_file']['value'].replace('\\', '/')).stem
        row_proof = entry['proof']
        result.append({
            'candidate_id': packet['id'], 'contract_id': contract['id'],
            'project_name': fields['project_contract']['value'],
            'scope': scope, 'building_floor': '、'.join(dict.fromkeys(re.findall(r'[A-Z]座\d+层', scope or ''))) or None,
            'project_type': '装修恢复（已核对范围文字）' if '装修恢复' in (scope or '') else None,
            'profession': profession, 'stage': fields['stage']['value'],
            'confirmed_by': draft.actor.username, 'confirmed_at': draft.created_at.isoformat(),
            'confirmed_at_local': timezone.localtime(draft.created_at, ZoneInfo('America/Los_Angeles')),
            'revision': draft.revision, 'revision_id': str(draft.id),
            'snapshot_sha256': draft.snapshot_sha256,
            'prices': [{'key': k, 'label': FIELDS[k], **fields[k], 'position': position(fields[k]['locator'])} for k in FIELDS],
            'context': [{'key': k, 'label': REVIEW_FIELDS[k], 'value': confirmed.get(k, {}).get('value'),
                         'state': fields[k]['state'], 'evidence_id': confirmed.get(k, {}).get('evidence_id')} for k in CONTEXT],
            'source_file': fields['source_file']['value'], 'source_sha256': packet['source_sha256'],
            'row_evidence_id': str(row_proof.id), 'row_position': position(row_proof.locator),
            'contract_evidence_id': fields['project_contract']['evidence_id'],
            'contract_position': position(fields['project_contract']['locator']),
            'unresolved': list(meta['unresolved']), 'confirmed_search_fields': confirmed,
            'contract_authority_state': contract['state'],
            'historical_reference_ready': meta['historical_reference_ready'],
            'settlement_approved': meta['settlement_approved'],
        })
    return result


def search_history(actor, text):
    terms = query_terms(text)
    records = confirmed_records(actor)
    cases = {}
    if terms:
        for row in records:
            reasons = []
            for term in terms:
                matches = [{'field': k, 'label': REVIEW_FIELDS[k], 'value': v['value']}
                           for k, v in row['confirmed_search_fields'].items()
                           if term.casefold() in v['value'].casefold()]
                if not matches:
                    break
                reasons.append({'term': term, 'matches': matches})
            else:
                item = {k: v for k, v in row.items() if k != 'confirmed_search_fields'}
                item['match_reasons'] = reasons
                case = cases.setdefault(row['contract_id'], {'contract_id': row['contract_id'],
                    'project_name': row['project_name'], 'records': []})
                case['records'].append(item)
    return {'query': text, 'terms': terms, 'executed': bool(terms),
            'eligible_count': len(records), 'case_count': len(cases),
            'price_count': sum(len(c['records']) for c in cases.values()),
            'cases': list(cases.values()), 'insufficient': INSUFFICIENT}
