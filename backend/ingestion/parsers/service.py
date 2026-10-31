"""Synchronous private parsing service. Technical parse permission is not a review grant."""
import hashlib
import importlib.metadata
from pathlib import Path
import uuid
import zipfile
import xml.etree.ElementTree as ET
import xlrd
from django.db import transaction
from backend.core.models import AuditEvent, Evidence, ExtractionSnapshot, SourceOccurrence
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from . import VERSION, REJECTED_VERSIONS
from .docx import parse_docx
from .workbook import parse_workbook, coordinate
from .legacy import parse_xls


def implementation_fingerprint():
    return canonical_digest({'files': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(Path(__file__).parent.glob('*.py'))},
        'libraries': {name: importlib.metadata.version(name) for name in ['xlrd', 'olefile']}})


def parse_stream(stream, extension):
    try:
        if extension in ['.xlsx', '.xlsm']: return parse_workbook(stream)
        if extension == '.docx': return parse_docx(stream)
        if extension == '.xls': return parse_xls(stream)
        return {'format': extension, 'state': 'unsupported', 'warnings': [
            'legacy_word_requires_controlled_conversion' if extension == '.doc' else 'outside_T07_parser_scope']}
    except IngestionError as exc:
        return {'format': extension, 'state': 'failed', 'warnings': [exc.code]}
    except (zipfile.BadZipFile, xlrd.XLRDError, ET.ParseError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        return {'format': extension, 'state': 'failed', 'warnings': ['malformed_or_unsupported_structure']}


def _block_walk(items):
    for block in items:
        yield block
        if block.get('blocks'): yield from _block_walk(block['blocks'])
        for row in block.get('rows', []):
            for cell in row['cells']: yield from _block_walk(cell['blocks'])


def evidence_entries(data):
    for si, sheet in enumerate(data.get('sheets', [])):
        for ri, row in enumerate(sheet['rows']):
            meaningful = [c for c in row['cells'].values() if c['value'] is not None or c.get('formula')]
            if not meaningful: continue
            refs = sorted(row['cells'], key=coordinate)
            locator = {'kind': 'excel', 'worksheet': sheet['name'], 'cell_range': refs[0] + ':' + refs[-1]}
            raw = '\t'.join(str(c['value']) if c['value'] is not None else '' for c in meaningful)
            yield locator, raw, f'/data/sheets/{si}/rows/{ri}'
    for block in _block_walk(data.get('body', []) + [b for p in data.get('other_parts', []) for b in p['blocks']]):
        if block['kind'] == 'paragraph':
            yield block['locator'], block['text'], block['locator']['block']


def parse_occurrence(occurrence_id, *, actor, storage, parser_version=VERSION):
    if not actor or not actor.is_active or not actor.has_perm('core.add_extractionsnapshot'):
        raise IngestionError('parse_permission_required')
    if parser_version in REJECTED_VERSIONS:
        raise IngestionError('parser_release_rejected')
    occurrence = SourceOccurrence.objects.select_related('asset').get(pk=occurrence_id)
    asset = occurrence.asset
    fingerprint = implementation_fingerprint()
    # Verify source even on replay. A frozen successful parse is not proof the
    # currently stored source is still intact.
    with storage.open_verified(asset.storage_key, asset.sha256, asset.size_bytes) as stream:
        previous = ExtractionSnapshot.objects.filter(occurrence=occurrence, input_sha256=asset.sha256,
                                                       parser_version=parser_version).first()
        if previous:
            if canonical_digest(previous.payload) != previous.payload_sha256:
                raise IngestionError('extraction_payload_corrupt')
            if previous.payload['implementation_sha256'] != fingerprint:
                raise IngestionError('parser_version_code_conflict')
            return previous
        data = parse_stream(stream, asset.extension)
    payload = {'schema_version': 'T07-extraction-v1', 'parser_version': parser_version,
        'implementation_sha256': fingerprint, 'input_sha256': asset.sha256,
        'state': data['state'], 'business_approved': False, 'data': data}
    with transaction.atomic():
        snapshot = ExtractionSnapshot.objects.create(occurrence=occurrence, input_sha256=asset.sha256,
            parser_version=parser_version, state=data['state'], payload=payload, payload_sha256=canonical_digest(payload))
        for locator, raw_text, pointer in evidence_entries(data):
            Evidence.objects.create(occurrence=occurrence, key='T07:' + canonical_digest(locator),
                locator=locator, locator_raw=("'" + locator['worksheet'] + "'!" + locator['cell_range']
                    if locator['kind'] == 'excel' else locator['block']),
                extraction_method='source_preserving_parser', extraction_version=parser_version, raw_text=raw_text,
                raw_observation={'extraction_id': str(snapshot.id), 'payload_sha256': snapshot.payload_sha256,
                                 'payload_pointer': pointer, 'extraction_state': snapshot.state})
        AuditEvent.objects.create(actor=actor, operation='source.parse', entity_type='ExtractionSnapshot',
            entity_id=snapshot.id, idempotency_key=uuid.uuid5(snapshot.id, 'source.parse'),
            payload={'parser_version': parser_version, 'state': snapshot.state, 'input_sha256': asset.sha256,
                     'payload_sha256': snapshot.payload_sha256})
    return snapshot
