"""Every candidate view reloads source/target authorization and mapping identity."""
from django.conf import settings
from django.core.exceptions import ValidationError
from backend.core.models import Evidence,ExtractionSnapshot
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from backend.ingestion.parsers import REJECTED_VERSIONS
from backend.workbench.services import visible_rows,projection
from .mapping import pointer_value
from .package import load_package

def visible_candidates(actor, *, candidate_ids=None, authority=None, review_metas=(), association_ids=()):
    package=load_package(settings.WORKBENCH_ROOT/'price-candidates')
    candidates=[r for r in package['records'] if candidate_ids is None or r['id'] in candidate_ids]
    if authority is None and candidate_ids is not None:
        from .batch_authority import BatchAuthority
        authority=BatchAuthority(actor)
    if authority is not None:
        authority.prepare(candidates,review_metas,association_ids)
        heads=authority.visible_heads(candidates)
    else:heads={str(r.occurrence_id):r for r in visible_rows(actor)}
    selected=[(r,heads[r['occurrence_id']]) for r in candidates if r.get('occurrence_id') in heads
        and r.get('association',{}).get('revision_id')==str(heads[r['occurrence_id']].id)]
    try:
        proof_ids={pid for r,_ in selected for pid in [r.get('source_evidence_id'),r.get('ocr_evidence_id')]+[f.get('evidence_id') for f in r['fields']] if pid}
        proofs=authority.proofs if authority is not None else {str(p.id):p for p in Evidence.objects.filter(pk__in=proof_ids).select_related('occurrence__asset')}
        snap_ids={r.get('extraction_snapshot_id') for r,_ in selected if r.get('extraction_snapshot_id')}
        snapshots=authority.snapshots if authority is not None else {str(s.id):s for s in ExtractionSnapshot.objects.filter(pk__in=snap_ids)}
    except (ValidationError,ValueError,TypeError):raise IngestionError('price_mapping_invalid') from None
    verified={};result=[]
    for row,head in selected:
        if row['source_id']!=head.occurrence.registry_id or row['source_sha256']!=head.occurrence.asset.sha256 or row['association'].get('contract_id')!=(str(head.contract_id) if head.contract_id else None):continue
        proof=proofs.get(row['source_evidence_id'])
        if not proof or proof.occurrence_id!=head.occurrence_id or proof.extraction_version in REJECTED_VERSIONS:continue
        auxiliary=proofs.get(row.get('ocr_evidence_id'))
        if row.get('ocr_evidence_id') and (not auxiliary or auxiliary.occurrence_id!=head.occurrence_id or auxiliary.locator.get('page')!=row['row_locator'].get('page')):continue
        snapshot=snapshots.get(row.get('extraction_snapshot_id'))
        if snapshot:
            if proof.locator!=row['row_locator']:continue
            if str(snapshot.id) not in verified:verified[str(snapshot.id)]=snapshot.payload_sha256==(authority.payload_digest(snapshot) if authority is not None else canonical_digest(snapshot.payload))
            if not verified[str(snapshot.id)] or snapshot.occurrence_id!=head.occurrence_id or snapshot.input_sha256!=row['source_sha256'] or snapshot.payload_sha256!=row['extraction_payload_sha256'] or snapshot.state!='parsed' or snapshot.parser_version in REJECTED_VERSIONS or proof.extraction_version!=snapshot.parser_version:continue
            if proof.raw_observation.get('extraction_id')!=str(snapshot.id) or proof.raw_observation.get('payload_sha256')!=snapshot.payload_sha256:continue
            cells=pointer_value(snapshot.payload,proof.raw_observation.get('payload_pointer')).get('cells',{})
            if any(f['evidence_id']!=str(proof.id) or f['locator'].get('worksheet')!=proof.locator.get('worksheet')
                or cells.get(f['locator'].get('cell_range'),{}).get('locator')!=f['locator']
                or cells.get(f['locator'].get('cell_range'),{}).get('value')!=f['source_text'] for f in row['fields']):continue
        elif row.get('extraction_snapshot_id') or row['row_locator'].get('kind')!='pdf' or proof.locator!={'kind':'file'} or any(f['evidence_id'] is not None for f in row['fields']):continue
        result.append({'packet':row,'association':projection(head),'proof':proof,'auxiliary':auxiliary})
    return result

def authorized_candidate(actor,candidate_id):
    result=next((r for r in visible_candidates(actor) if r['packet']['id']==candidate_id),None)
    if not result:raise IngestionError('price_candidate_unavailable')
    return result
