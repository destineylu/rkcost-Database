"""Local, bounded PDF/image OCR. Results are evidence candidates, never prices.

The Windows provider is optional/platform-specific; no network or hosted model.
ROI inputs are engineering annotations tied to a verified page pixel size, not
proof that the annotated row code or table semantics are correct.
"""
import hashlib
import importlib.metadata
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unicodedata
import uuid
from PIL import Image
import pypdfium2 as pdfium
from backend.core.validation import canonical_digest
from .storage import IngestionError, beneath, reject_links

VERSION = 'T08-local-v1'
FIELDS = ['code', 'description', 'unit', 'quantity_basis', 'labor_A', 'material_B',
          'auxiliary_C', 'markup_D', 'unit_price_E', 'note_visible_in_row']
MAX_PAGE_PIXELS = 8_000_000


class DerivedStore:
    """Private content-addressed PNG store; no user filenames or public URLs."""
    def __init__(self, root):
        self.root = Path(root).absolute()
        reject_links(self.root); self.root.mkdir(parents=True, exist_ok=True)

    def open(self, record):
        sha = record['sha256']
        if not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{64}', sha):
            raise IngestionError('invalid_derived_hash')
        key = f'png/{sha[:2]}/{sha}.png'
        if record['key'] != key: raise IngestionError('invalid_derived_key')
        path = beneath(self.root, key)
        try: raw = path.read_bytes()
        except FileNotFoundError: raise IngestionError('derived_missing') from None
        if hashlib.sha256(raw).hexdigest() != sha or len(raw) != record['bytes']:
            raise IngestionError('derived_corrupt')
        return path

    def put(self, image):
        stream = io.BytesIO(); image.save(stream, format='PNG'); raw = stream.getvalue()
        if len(raw) > 32 * 1024 * 1024: raise IngestionError('derived_size_limit')
        sha = hashlib.sha256(raw).hexdigest(); key = f'png/{sha[:2]}/{sha}.png'
        destination = beneath(self.root, key); destination.parent.mkdir(parents=True, exist_ok=True)
        stage_dir = beneath(self.root, 'staging'); stage_dir.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=stage_dir, delete=False) as stage:
            stage.write(raw); stage.flush(); os.fsync(stage.fileno()); temp = Path(stage.name)
        try:
            try: os.link(temp, destination)
            except FileExistsError: pass
            record = {'sha256': sha, 'key': key, 'bytes': len(raw), 'width': image.width, 'height': image.height}
            self.open(record); return record
        finally: temp.unlink()


class WindowsOCR:
    def __init__(self, store, timeout=55):
        self.store, self.timeout = store, timeout

    def _run(self, request=None):
        if os.name != 'nt': raise IngestionError('local_ocr_platform_unavailable')
        exe = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        args = [str(exe), '-NoProfile', '-NonInteractive', '-File', str(Path(__file__).with_name('ocr_windows.ps1'))]
        request_path = None
        try:
            if request is not None:
                directory = beneath(self.store.root, 'requests'); directory.mkdir(exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=directory, suffix='.json', mode='w', encoding='utf8', delete=False) as f:
                    json.dump(request, f, ensure_ascii=False); request_path = Path(f.name)
                args += ['-RequestPath', str(request_path)]
            result = subprocess.run(args, shell=False, capture_output=True, timeout=self.timeout)
            if result.returncode: raise IngestionError('local_ocr_process_failed')
            try: return json.loads(result.stdout.decode('utf-8-sig'))
            except (ValueError, UnicodeError): raise IngestionError('local_ocr_invalid_response') from None
        except subprocess.TimeoutExpired: raise IngestionError('local_ocr_timeout') from None
        finally:
            if request_path is not None: request_path.unlink(missing_ok=True)

    def capability(self): return self._run()

    def recognize(self, jobs):
        from django.conf import settings
        # PDF prices now come from native Excel; the workbench runtime never starts new OCR.
        if getattr(settings, 'PDF_OCR_DISABLED', False):
            raise IngestionError('pdf_ocr_disabled_native_excel_primary')
        if not jobs or len(jobs) > 8 or len({j['id'] for j in jobs}) != len(jobs):
            raise IngestionError('ocr_batch_limit_or_duplicate')
        request = {'jobs': [{'id': j['id'], 'path': str(self.store.open(j['image']))} for j in jobs]}
        response = self._run(request)
        results = response.get('results')
        if not isinstance(results, list) or len(results) != len(jobs) or {r.get('id') for r in results} != {j['id'] for j in jobs}:
            raise IngestionError('ocr_response_job_mismatch')
        for job in jobs:
            result = next(r for r in results if r['id'] == job['id'])
            validate_result(result, job['image'])
        return response


def validate_result(result, image):
    if result.get('state') == 'failed': return
    if result.get('state') != 'recognized' or not isinstance(result.get('text'), str):
        raise IngestionError('ocr_invalid_result')
    if (result.get('width'), result.get('height')) != (image['width'], image['height']):
        raise IngestionError('ocr_image_size_mismatch')
    if not isinstance(result.get('lines'), list): raise IngestionError('ocr_invalid_result')
    for line in result['lines']:
        if not isinstance(line.get('words'), list): raise IngestionError('ocr_invalid_result')
        for word in line['words']:
            if not isinstance(word.get('text'), str): raise IngestionError('ocr_invalid_result')
            values = [word.get(k) for k in ['x','y','width','height']]
            if any(type(v) not in [int,float] or not math.isfinite(v) or v < 0 for v in values):
                raise IngestionError('ocr_invalid_box')
            x,y,w,h = values
            if w <= 0 or h <= 0 or x+w > image['width']+1 or y+h > image['height']+1:
                raise IngestionError('ocr_invalid_box')


def render_page(stream, page_number, store):
    """Page-number and pixel caps; keep scale, physical dimensions and rotation."""
    if type(page_number) is not int or page_number < 1: raise IngestionError('invalid_pdf_page')
    try:
        with pdfium.PdfDocument(stream) as document:
            if page_number > len(document): raise IngestionError('invalid_pdf_page')
            page = document[page_number-1]
            try:
                width,height = page.get_size()
                if width <= 0 or height <= 0: raise IngestionError('invalid_pdf_dimensions')
                scale = min(3, 2500/max(width,height))
                if math.ceil(width*scale)*math.ceil(height*scale) > MAX_PAGE_PIXELS:
                    raise IngestionError('pdf_pixel_limit')
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil().convert('RGB')
                    record = store.put(image); image.close()
                finally: bitmap.close()
                return {**record, 'page': page_number, 'page_count': len(document), 'scale': scale,
                    'pdf_size_points': [width,height], 'pdf_rotation': page.get_rotation(),
                    'coordinate_system': 'rendered_page_pixels_top_left; annotations not PDF user-space boxes'}
            finally: page.close()
    except pdfium.PdfiumError: raise IngestionError('pdf_render_failed') from None


def crop_region(page, rect, scale, store, expected_page_size):
    if [page['width'],page['height']] != expected_page_size:
        raise IngestionError('roi_page_size_mismatch')
    if not isinstance(rect, (list,tuple)) or len(rect)!=4 or any(type(v) is not int for v in rect):
        raise IngestionError('invalid_roi')
    l,t,r,b=rect
    if not (0 <= l < r <= page['width'] and 0 <= t < b <= page['height']):
        raise IngestionError('invalid_roi')
    if type(scale) not in [float,int] or not math.isfinite(scale) or not 1 <= scale <= 4:
        raise IngestionError('invalid_crop_scale')
    with Image.open(store.open(page)) as original:
        cropped = original.crop(rect)
        image = cropped.resize((round((r-l)*scale),round((b-t)*scale)), Image.Resampling.LANCZOS)
        try: record = store.put(image)
        finally: cropped.close(); image.close()
    # Rounded resize factors differ slightly in X/Y; use actual factors for boxes.
    return {**record, 'page': page['page'], 'rect_page_pixels': list(rect),
        'scale_xy': [record['width']/(r-l),record['height']/(b-t)],
        'page_image_sha256': page['sha256']}


def words_on_page(result, crop):
    if result['state'] != 'recognized': return []
    x0,y0,_,_=crop['rect_page_pixels']; sx,sy=crop['scale_xy']
    return [{'line':li,'text':w['text'], 'box_page_pixels':
        [x0+w['x']/sx,y0+w['y']/sy,x0+(w['x']+w['width'])/sx,y0+(w['y']+w['height'])/sy]}
        for li,line in enumerate(result['lines']) for w in line['words']]


def split_columns(result, crop, borders):
    if len(borders)!=11 or any(type(v) is not int for v in borders) or borders!=sorted(set(borders)):
        raise IngestionError('invalid_column_borders')
    if borders[0] > crop['rect_page_pixels'][0] or borders[-1] < crop['rect_page_pixels'][2]:
        raise IngestionError('column_borders_outside_roi')
    groups={key:{} for key in FIELDS}; ambiguous=[]
    words=words_on_page(result,crop)
    for word in words:
        left,_,right,_=word['box_page_pixels']
        fits=[i for i in range(10) if borders[i] <= left and right <= borders[i+1]]
        if len(fits)!=1:
            ambiguous.append(word); continue
        groups[FIELDS[fits[0]]].setdefault(word['line'],[]).append(word)
    columns={key:'\n'.join(''.join(w['text'] for w in sorted(ws,key=lambda w:w['box_page_pixels'][0]))
        for _,ws in sorted(lines.items())) or None for key,lines in groups.items()}
    return {'raw_columns':columns,'words_page_coordinates':words,'cross_column_words':ambiguous,
        'note_scope':'requires_full_page; no_forward_fill', 'business_approved':False}


def numeric_diagnostic(raw):
    if raw is None: return None
    # Keep raw tokens alongside this syntax-only candidate. No comma-to-dot,
    # digit guessing, arithmetic recovery, language-model fill or price approval.
    value = unicodedata.normalize('NFKC',raw).replace(' ','')
    return value if re.fullmatch(r'[0-9]+\.[0-9]{2}',value) else None


def fingerprint(capability, rois):
    paths=[Path(__file__),Path(__file__).with_name('ocr_windows.ps1')]
    return canonical_digest({'version':VERSION,'code':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        'libraries':{n:importlib.metadata.version(n) for n in ['Pillow','pypdfium2']},
        'capability':capability,'roi_annotations':rois,'render':'min(3,2500/max(size)); RGB',
        'variants':{'row':'min(2,2450/width)','price_column':'4x, 2 pixel border inset'}})


def persist_snapshot(occurrence, *, actor, storage, payload):
    """Private engineering import; OCR evidence is always incomplete for pricing."""
    from django.db import transaction
    from backend.core.models import ExtractionSnapshot, Evidence, AuditEvent
    if not actor or not actor.is_active or not actor.has_perm('core.add_extractionsnapshot'):
        raise IngestionError('parse_permission_required')
    if payload.get('state') != 'partial' or payload.get('business_approved') is not False:
        raise IngestionError('ocr_candidate_state_required')
    if payload.get('input_sha256') != occurrence.asset.sha256: raise IngestionError('ocr_source_mismatch')
    with storage.open_verified(occurrence.asset.storage_key,occurrence.asset.sha256,occurrence.asset.size_bytes): pass
    version=payload['parser_version']; digest=canonical_digest(payload)
    prior=ExtractionSnapshot.objects.filter(occurrence=occurrence,input_sha256=occurrence.asset.sha256,parser_version=version).first()
    if prior:
        if prior.payload_sha256!=canonical_digest(prior.payload) or prior.payload_sha256!=digest:
            raise IngestionError('ocr_snapshot_version_conflict')
        return prior
    with transaction.atomic():
        snapshot=ExtractionSnapshot.objects.create(occurrence=occurrence,input_sha256=occurrence.asset.sha256,
            parser_version=version,state='partial',payload=payload,payload_sha256=digest)
        for ri,row in enumerate(payload['rows']):
            Evidence.objects.create(occurrence=occurrence,key='T08:'+row['sample_id'],
                locator={'kind':'pdf','page':row['page'],'region':row['row_crop']['rect_page_pixels']},
                locator_raw=f"PDF p{row['page']} annotated candidate {row['expected_code']}",
                extraction_method='local_ocr_candidate',extraction_version=version,
                raw_text=row['row_ocr'].get('text'),raw_observation={'extraction_state':'partial',
                    'extraction_id':str(snapshot.id),'payload_sha256':digest,'payload_pointer':f'/rows/{ri}',
                    'row_image':row['row_crop'],'page_image':row['page_image'],
                    'coordinate_system':'rendered_page_pixels_top_left','business_approved':False})
        AuditEvent.objects.create(actor=actor,operation='source.ocr',entity_type='ExtractionSnapshot',entity_id=snapshot.id,
            idempotency_key=uuid.uuid5(snapshot.id,'source.ocr'),payload={'parser_version':version,'payload_sha256':digest})
    return snapshot


def open_preview(evidence_id, *, user, store):
    """Original occurrence authorization applies to every derived row preview."""
    from backend.core.models import Evidence, ExtractionSnapshot, can_view_evidence
    try: evidence=Evidence.objects.select_related('occurrence').get(pk=uuid.UUID(str(evidence_id)))
    except (ValueError,TypeError,AttributeError,Evidence.DoesNotExist):
        raise IngestionError('evidence_unavailable') from None
    if not can_view_evidence(user,evidence) or evidence.extraction_method!='local_ocr_candidate':
        raise IngestionError('evidence_unavailable')
    observation=evidence.raw_observation
    try:
        snapshot=ExtractionSnapshot.objects.get(pk=observation['extraction_id'],occurrence=evidence.occurrence)
        if canonical_digest(snapshot.payload)!=snapshot.payload_sha256 or observation['payload_sha256']!=snapshot.payload_sha256:
            raise IngestionError('ocr_snapshot_corrupt')
        index=int(observation['payload_pointer'].removeprefix('/rows/'))
        if index<0: raise ValueError()
        row=snapshot.payload['rows'][index]
        if row['row_crop']!=observation['row_image']: raise IngestionError('ocr_snapshot_corrupt')
        return store.open(row['row_crop']).open('rb')
    except (KeyError,ValueError,IndexError,ExtractionSnapshot.DoesNotExist):
        raise IngestionError('ocr_snapshot_corrupt') from None
