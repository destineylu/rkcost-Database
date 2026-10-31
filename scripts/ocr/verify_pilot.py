"""Re-open saved sources, crops and immutable OCR evidence; no OCR rerun or writes to facts."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
from PIL import Image
from jsonschema import Draft202012Validator
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from backend.core.models import ExtractionSnapshot,Evidence,SourceOccurrence,SourceGrant,PriceRevision,PricePublication
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,beneath,digest_stream
from backend.ingestion.ocr_adapter import (DerivedStore,WindowsOCR,fingerprint,persist_snapshot,
    render_page,words_on_page,split_columns,validate_result)
from django.contrib.auth.models import User

checks=[]
def check(name,passed):
    checks.append({'check':name,'passed':bool(passed)})
    if not passed:raise AssertionError(name)
def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
pilot=read('docs/ocr/pilot-verification.json');manifest=read('data/ocr/pilot-manifest.json')
schema=read('docs/ocr/extraction-schema.json');validator=Draft202012Validator(schema)
store=DerivedStore(ROOT/'runtime/registry/ocr-images');storage=LocalStorage(ROOT/'runtime/registry/evidence')
inventory={r['id']:r for r in read('docs/plans/evidence/inventory.json')}
actor=User.objects.get(username='system-t08-private-ocr')
check('technical identity no interactive password/staff/admin',not actor.has_usable_password() and not actor.is_staff and not actor.is_superuser)
capability=WindowsOCR(store).capability()
check('current engine signature unchanged',capability==read('docs/ocr/capability.json'))
signature=fingerprint(capability,manifest); versions=set(); page_rgb_verified=set(); picture_keys=set()
for info in pilot['snapshots']:
    snapshot=ExtractionSnapshot.objects.select_related('occurrence__asset').get(pk=info['snapshot_id'])
    payload=snapshot.payload;versions.add(snapshot.parser_version)
    check('schema '+info['source_id'],not list(validator.iter_errors(payload)))
    check('immutable payload hash '+info['source_id'],canonical_digest(payload)==snapshot.payload_sha256==info['payload_sha256'])
    check('implementation/config hash '+info['source_id'],payload['implementation_sha256']==signature)
    check('ROI manifest hash '+info['source_id'],payload['manifest_sha256']==canonical_digest(manifest))
    check('source sha '+info['source_id'],payload['input_sha256']==snapshot.occurrence.asset.sha256==inventory[info['source_id']]['sha256'])
    record=inventory[info['source_id']]
    with beneath(ROOT,record['path']).open('rb') as f:pair=digest_stream(f)
    check('original fingerprint '+info['source_id'],pair==(record['sha256'],record['bytes']))
    with storage.open_verified(snapshot.occurrence.asset.storage_key,*pair):pass
    for row in payload['rows']:
        sample=row['sample_id']; annotation=next(r for r in manifest['rows'] if r['sample_id']==sample)
        check('ROI immutable '+sample,all(row[k]==v for k,v in annotation.items()))
        page=row['page_image']; rect=row['row_crop']['rect_page_pixels']
        check('page coordinate size '+sample,[page['width'],page['height']]==annotation['page_size_pixels'])
        check('crop page pointer '+sample,row['row_crop']['page_image_sha256']==row['price_crop']['page_image_sha256']==page['sha256'])
        if page['sha256'] not in page_rgb_verified:
            # Re-render the verified original again, not a stale tmp image.
            with storage.open_verified(snapshot.occurrence.asset.storage_key,*pair) as f:
                fresh=render_page(f,row['page'],store)
            check('deterministic current source render '+sample,fresh['sha256']==page['sha256'])
            with Image.open(store.open(page)) as im:rgb=hashlib.sha256(im.convert('RGB').tobytes()).hexdigest()
            check('legacy ROI page RGB reproducible '+sample,rgb==annotation['legacy_page_rgb_sha256'])
            page_rgb_verified.add(page['sha256'])
        for key,result_key in [('row_crop','row_ocr'),('price_crop','price_ocr')]:
            crop=row[key];picture_keys.add(crop['key'])
            with Image.open(store.open(crop)) as im: size=list(im.size)
            check('derived hash/size '+sample+' '+key,size==[crop['width'],crop['height']])
            validate_result(row[result_key],crop)
            check('provider image/box contract '+sample+' '+key,True)
            l,t,r,b=crop['rect_page_pixels']
            for wi,word in enumerate(words_on_page(row[result_key],crop)):
                x1,y1,x2,y2=word['box_page_pixels']
                check(f'back projected word inside source ROI {sample} {key} {wi}',l-1<=x1<x2<=r+1 and t-1<=y1<y2<=b+1)
        check('column partition reproducible '+sample,split_columns(row['row_ocr'],row['row_crop'],row['columns_page_pixels'])==row['columns'])
        proof=Evidence.objects.get(occurrence=snapshot.occurrence,key='T08:'+sample,extraction_version=snapshot.parser_version)
        check('source occurrence/page proof '+sample,proof.locator['page']==row['page'] and proof.raw_observation['extraction_id']==str(snapshot.id)
            and proof.raw_observation['payload_sha256']==snapshot.payload_sha256 and proof.raw_observation['extraction_state']=='partial')
    before=ExtractionSnapshot.objects.count(),Evidence.objects.count()
    check('same payload replay '+info['source_id'],persist_snapshot(snapshot.occurrence,actor=actor,storage=storage,payload=payload).id==snapshot.id)
    check('no replay additions '+info['source_id'],before==(ExtractionSnapshot.objects.count(),Evidence.objects.count()))
check('34 OCR rows and 68 images',pilot['rows']==len(manifest['rows'])==34 and pilot['ocr_images']==68)
check('engine job success is not text accuracy',pilot['successful_images']==68 and pilot['formal_accuracy'] is None)
check('no independent labels invented',pilot['independent_gold_rows']==0)
check('six unknown codes remain unknown in both scans', {r['code'] for r in pilot['comparisons'] if r['unknown_baseline_preserved']}=={'3.84','3.85','3.86','3.87','3.115','3.145'}
    and all(r['pending_price_for_workbench'] is None for r in pilot['comparisons'] if r['unknown_baseline_preserved']))
check('3.100 not invented',all(r['expected_code']!='3.100' for r in manifest['rows']))
check('no persistent business price/grant',PriceRevision.objects.count()==PricePublication.objects.count()==SourceGrant.objects.count()==0)
for path,sha in pilot['frozen_input_sha256'].items():check('frozen baseline unchanged '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
native=read('docs/parsers/pilot-verification.json')
# Verify all native-v2 payloads remain intact independent of OCR additions.
for snapshot in ExtractionSnapshot.objects.filter(parser_version='T07-native-v2'):
    prior=next(r for r in native['sources'] if r['snapshot_id']==str(snapshot.id))
    check('native v2 payload unchanged '+snapshot.occurrence.registry_id,canonical_digest(snapshot.payload)==snapshot.payload_sha256==prior['payload_sha256'])
with (ROOT/'data/ocr/review.csv').open(encoding='utf-8-sig',newline='') as f:reviews=list(csv.DictReader(f))
check('34 distinct review tasks',len(reviews)==34 and len({r['sample_id'] for r in reviews})==34)
check('initial human decisions are blank',all(not any(r.get(k) for k in ['reviewer_1','reviewer_2','decision','corrected_price','approved_at']) for r in reviews))
result={'task':'T08','checks_passed':len(checks),'failures':0,'checks':checks,'versions':sorted(versions),
    'fresh_pages_reproduced':len(page_rgb_verified),'crop_hashes_verified':len(picture_keys),
    'OCR_schema_valid':True,'source_and_native_baselines_unchanged':True,'review_tasks':len(reviews),
    'independent_gold_rows':0,'formal_accuracy':None,'price_publications':0,'source_grants':0}
(ROOT/'docs/ocr/verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False))
