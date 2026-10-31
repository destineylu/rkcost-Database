"""Small local OCR study; same-source agreement, not an accuracy benchmark."""
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import statistics
import sys
import time
from collections import Counter
from PIL import Image

ROOT=Path(__file__).resolve().parents[2]; sys.path.insert(0,str(ROOT)); sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from django.contrib.auth.models import User, Permission
from backend.core.models import SourceOccurrence, ExtractionSnapshot, Evidence, PriceRevision, PricePublication, SourceGrant
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage, digest_stream, beneath
from backend.ingestion.ocr_adapter import (VERSION, DerivedStore, WindowsOCR, render_page, crop_region,
    split_columns, numeric_diagnostic, fingerprint, persist_snapshot)

OUT=ROOT/'docs/ocr'; OUT.mkdir(parents=True,exist_ok=True)
DATA=ROOT/'data/ocr'; DATA.mkdir(parents=True,exist_ok=True)
storage=LocalStorage(ROOT/'runtime/registry/evidence')
derived=DerivedStore(ROOT/'runtime/registry/ocr-images')
provider=WindowsOCR(derived)
capability=provider.capability()
(OUT/'capability.json').write_text(json.dumps(capability,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
assert capability['available'], 'Local Chinese OCR unavailable; do not upload or guess prices'
print(json.dumps(capability,ensure_ascii=False),flush=True)
codes=['2.17','2.18','3.49','3.50','3.56','3.84','3.85','3.86','3.87','3.115','3.145','3.146','3.147','3.171','3.173','3.185','3.188']
old_geometry=json.loads((ROOT/'tmp/review03/quote-row-manifest.json').read_text(encoding='utf8'))
facts={r['code']:r for r in json.loads((ROOT/'data/gold/framework-086/price-facts.json').read_text(encoding='utf8'))}
latest={r['code']:r for r in json.loads((ROOT/'data/gold/framework-086/supplement-03/row-review.json').read_text(encoding='utf8'))}
annotations=[]
for r in old_geometry:
    if r['code'] not in codes: continue
    with Image.open(ROOT/f"tmp/gold/ocr-images/{r['source_id']}-p{r['page']:02}.png") as im:
        size=list(im.size); pixels=hashlib.sha256(im.convert('RGB').tobytes()).hexdigest()
    annotations.append({'sample_id':r['source_id']+'-'+r['code'],'source_id':r['source_id'],
        'source_sha256':r['sha256'],'expected_code':r['code'],'page':r['page'],
        'rect_page_pixels':r['rect_original_pixels'],'columns_page_pixels':r['column_borders_original_pixels'],
        'page_size_pixels':size,'legacy_page_rgb_sha256':pixels,
        'annotation_status':'engineering_only; count-agree legacy geometry; code/content not business reviewed'})
assert len(annotations)==34 and '3.100' not in facts
manifest={'version':'T08-roi-v1','business_approved':False,'rows':annotations,
    'absent_row':'3.100; no ROI invented','selection':'purposeful risk coverage; not random/independent benchmark'}
manifest_path=DATA/'pilot-manifest.json'
if manifest_path.exists() and json.loads(manifest_path.read_text(encoding='utf8'))!=manifest:
    raise RuntimeError('ROI manifest changed: create a new manifest version')
manifest_path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
signature=fingerprint(capability,manifest)
version=VERSION+':'+signature[:24]
actor,created=User.objects.get_or_create(username='system-t08-private-ocr',defaults={'is_staff':False})
if created: actor.set_unusable_password(); actor.save()
assert not actor.has_usable_password() and not actor.is_staff and not actor.is_superuser
actor.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='add_extractionsnapshot'))
actor=User.objects.get(pk=actor.pk)
inventory={r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))}
frozen_paths=['eval/candidates/price-records.json','eval/candidates/build-manifest.json',
    'data/gold/framework-086/price-facts.json','data/gold/framework-086/supplement-03/row-review.json']
frozen={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in frozen_paths}
originals={}
for sid in ['F3529','F2047']:
    with beneath(ROOT,inventory[sid]['path']).open('rb') as f: pair=digest_stream(f)
    assert pair==(inventory[sid]['sha256'],inventory[sid]['bytes'])
    originals[sid]=pair
start=time.perf_counter(); pages={}; rows=[]; jobs=[]
for annotation in annotations:
    sid=annotation['source_id']; key=(sid,annotation['page'])
    occurrence=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id=sid)
    assert occurrence.asset.sha256==annotation['source_sha256']
    if key not in pages:
        with storage.open_verified(occurrence.asset.storage_key,occurrence.asset.sha256,occurrence.asset.size_bytes) as stream:
            page=render_page(stream,annotation['page'],derived)
        with Image.open(derived.open(page)) as im: fresh_pixels=hashlib.sha256(im.convert('RGB').tobytes()).hexdigest()
        # Legacy ROI is accepted only when full-page RGB bytes reproduce exactly.
        # Same dimensions alone are insufficient when rotation/renderer differs.
        assert fresh_pixels==annotation['legacy_page_rgb_sha256'], 'Recalibrate geometry on fresh page; never silently reuse stale ROI'
        pages[key]={**page,'rgb_sha256':fresh_pixels,'legacy_pixel_agreement':True}
    page=pages[key]; rect=annotation['rect_page_pixels']; cols=annotation['columns_page_pixels']
    row_crop=crop_region(page,rect,min(2,2450/(rect[2]-rect[0])),derived,annotation['page_size_pixels'])
    price_crop=crop_region(page,[cols[8]+2,rect[1],cols[9]-2,rect[3]],4,derived,annotation['page_size_pixels'])
    row={**annotation,'page_image':page,'row_crop':row_crop,'price_crop':price_crop}
    rows.append(row)
    jobs += [{'id':annotation['sample_id']+':row','image':row_crop},{'id':annotation['sample_id']+':price','image':price_crop}]
render_seconds=time.perf_counter()-start
ocr_start=time.perf_counter(); responses={}; batches=[]
for offset in range(0,len(jobs),8):
    timer=time.perf_counter(); result=provider.recognize(jobs[offset:offset+8])
    assert result['capability']==capability, 'Engine changed during pilot'
    responses.update({r['id']:r for r in result['results']})
    batches.append({'jobs':len(result['results']),'wall_seconds':time.perf_counter()-timer,
        'process_peak_working_set_bytes':result['process_peak_working_set_bytes']})
    print('OCR images',min(offset+8,len(jobs)),'/',len(jobs),flush=True)
ocr_seconds=time.perf_counter()-ocr_start
comparisons=[]
for row in rows:
    sample=row['sample_id']; code=row['expected_code']; baseline=facts[code]
    row['row_ocr']=responses[sample+':row']; row['price_ocr']=responses[sample+':price']
    row['columns']=split_columns(row['row_ocr'],row['row_crop'],row['columns_page_pixels'])
    raw=row['columns']['raw_columns']; row_number=numeric_diagnostic(raw['unit_price_E'])
    price_number=numeric_diagnostic(''.join(''.join(w['text'] for w in sorted(l['words'],key=lambda w:w['x']))
        for l in row['price_ocr'].get('lines',[])))
    old=latest[code]['versions'][row['source_id']]
    previous=baseline['unit_price_raw']
    comparisons.append({'sample_id':sample,'source_id':row['source_id'],'code':code,'page':row['page'],
        'previous_unapproved_price':previous,'previous_unapproved_unit':baseline['unit_raw'],
        'old_row_ocr_price':old['numeric_ocr_candidates']['unit_price_E'],
        'row_price_diagnostic':row_number,'column_price_diagnostic':price_number,
        'row_agrees_previous':None if previous is None else row_number==previous,
        'column_agrees_previous':None if previous is None else price_number==previous,
        'two_variants_agree':row_number is not None and row_number==price_number,
        'raw_code':raw['code'],'code_diagnostic_agrees':(raw['code'] or '').replace(' ','')==code,
        'raw_unit':raw['unit'],'raw_description':raw['description'],
        'raw_note':raw['note_visible_in_row'],'cross_column_word_count':len(row['columns']['cross_column_words']),
        'pending_price_for_workbench':previous, 'unknown_baseline_preserved':previous is None,
        'business_approved':False,'formal_accuracy':None,
        'warnings':['all_fields_require_original_review','no_merged_note_fill','authority_not_confirmed']+
            (['unknown_price_no_recovery'] if previous is None else [])+
            (['variants_disagree'] if row_number!=price_number else []),
        'current_visual_observation':latest[code].get('selected_visual_observation')})
snapshot_results=[]; counts_before=ExtractionSnapshot.objects.count(),Evidence.objects.count()
for sid in ['F3529','F2047']:
    occurrence=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id=sid)
    payload={'schema_version':'T08-ocr-v1','parser_version':version,'implementation_sha256':signature,
        'input_sha256':occurrence.asset.sha256,'state':'partial','business_approved':False,
        'capability':capability,'manifest_sha256':canonical_digest(manifest),
        'library_versions':{n:importlib.metadata.version(n) for n in ['Pillow','pypdfium2']},
        'rows':[r for r in rows if r['source_id']==sid]}
    previous=ExtractionSnapshot.objects.filter(occurrence=occurrence,parser_version=version).first()
    if previous:
        # OCR timings are observations, not deterministic text. Preserve the first
        # immutable run and report fresh-run text differences separately.
        if previous.payload['implementation_sha256']!=signature: raise RuntimeError('version conflict')
        snapshot=previous
    else: snapshot=persist_snapshot(occurrence,actor=actor,storage=storage,payload=payload)
    snapshot_results.append({'source_id':sid,'snapshot_id':str(snapshot.id),'payload_sha256':snapshot.payload_sha256,
        'rows':len(snapshot.payload['rows']),'state':snapshot.state,'parser_version':version})
counts_after=ExtractionSnapshot.objects.count(),Evidence.objects.count()
for info in snapshot_results:
    snapshot=ExtractionSnapshot.objects.get(pk=info['snapshot_id'])
    assert persist_snapshot(snapshot.occurrence,actor=actor,storage=storage,payload=snapshot.payload).id==snapshot.id
assert counts_after==(ExtractionSnapshot.objects.count(),Evidence.objects.count())
assert PriceRevision.objects.count()==PricePublication.objects.count()==SourceGrant.objects.count()==0
for sid,pair in originals.items():
    with beneath(ROOT,inventory[sid]['path']).open('rb') as f: assert digest_stream(f)==pair
assert frozen=={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in frozen_paths}
result={'task':'T08','selection':'17 risk-selected codes x 2 related scans; not independent benchmark',
    'rows':len(rows),'pages_rendered':len(pages),'ocr_images':len(jobs),
    'successful_images':sum(r['state']=='recognized' for r in responses.values()),
    'unknown_price_rows':sum(r['previous_unapproved_price'] is None for r in comparisons),
    'nonempty_previous_price_rows':sum(r['previous_unapproved_price'] is not None for r in comparisons),
    'row_price_agreement_count':sum(r['row_agrees_previous'] is True for r in comparisons),
    'column_price_agreement_count':sum(r['column_agrees_previous'] is True for r in comparisons),
    'code_agreement_count':sum(r['code_diagnostic_agrees'] for r in comparisons),
    'variant_disagreement_count':sum(r['row_price_diagnostic']!=r['column_price_diagnostic'] for r in comparisons),
    'render_seconds':render_seconds,'ocr_wall_seconds':ocr_seconds,
    'median_recognition_ms':statistics.median(r['elapsed_ms'] for r in responses.values()),
    'batches':batches,'snapshots':snapshot_results,'counts_before':counts_before,'counts_after':counts_after,
    'replay_added_facts':0,'originals_and_frozen_inputs_unchanged':True,'frozen_input_sha256':frozen,
    'independent_gold_rows':0,'formal_accuracy':None,'price_publications':0,'source_grants':0,
    'cloud_calls':0,'HTTP_verified':False,'comparisons':comparisons,'pages':list(pages.values())}
(OUT/'pilot-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
review_path=DATA/'review.csv'
human=['reviewer_1','reviewer_2','decision','corrected_price','corrected_unit','confirmed_scope','authority_evidence','approved_at']
if review_path.exists():
    with review_path.open(encoding='utf-8-sig',newline='') as f:
        if any(any(r.get(k) for k in human) for r in csv.DictReader(f)):
            raise RuntimeError('Human review present: preserve CSV and use a new revision')
else:
    entries=[]
    for c in comparisons:
        entry={k:c[k] for k in ['sample_id','source_id','code','page','previous_unapproved_price','row_price_diagnostic',
            'column_price_diagnostic','raw_code','raw_unit','raw_description','raw_note']}
        row=next(r for r in rows if r['sample_id']==c['sample_id'])
        entry.update(source_sha256=row['source_sha256'],row_image_key=row['row_crop']['key'],page_image_key=row['page_image']['key'])
        entry.update({k:'' for k in human}); entries.append(entry)
    with review_path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(entries[0]));w.writeheader();w.writerows(entries)
print(json.dumps({k:v for k,v in result.items() if k not in ['comparisons','pages','batches','frozen_input_sha256']},ensure_ascii=False,indent=2))
