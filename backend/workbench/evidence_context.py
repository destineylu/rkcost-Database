"""Business meaning of a work-measurement original: which repair order uses it and what the row says."""
from backend.core.models import WorkOrder


def measurement_context(proof):
    """None unless the evidence is a quantity row uploaded or generated for a work order."""
    if proof.extraction_method != 'native_work_quantity_upload':
        return None
    key = str(proof.pk)
    for work in WorkOrder.objects.order_by('-created_at')[:500]:
        data = work.source_snapshot or {}
        for line in list(data.get('lines', [])) + list(data.get('supplementary', [])):
            if line.get('measurement_evidence_id') == key:
                evidence = line.get('upload_evidence') or {}
                return {'work_key': work.key, 'row': evidence.get('row', ''), 'name': line.get('name', ''), 'specification': line.get('specification', ''),
                        'unit': line.get('unit', ''), 'quantity': line.get('quantity', ''), 'supplementary': bool(line.get('supplementary')),
                        'unit_price': line.get('unit_price', ''), 'reason': line.get('reason', ''), 'repair': data.get('repair') or {}}
    return None
