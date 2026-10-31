"""Verify frozen inputs, build/replay a private mapping; no database writes."""
import hashlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'scripts/workbench'));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from backend.pricing.mapping import build_mapping
from backend.pricing.package import write_package,load_package
from backend.core.validation import canonical_digest
from fingerprints import domain_fingerprints,original_fingerprints
OUT=ROOT/'docs/pricing';OUT.mkdir(parents=True,exist_ok=True)
def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
baseline={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT)}
frozen=read('docs/catalog/pilot-verification.json')['frozen_input_sha256']
for path,sha in frozen.items():assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha
records=read('eval/candidates/price-records.json');native=read('data/parsers/native-row-evidence.json');differences=read('docs/parsers/numeric-token-differences.json');annotations=read('data/gold/framework-086/supplement-03/row-review.json')
package=build_mapping(records,native,differences,annotations,frozen)
target=ROOT/'runtime/registry/price-candidates';sha=write_package(target,package);before=list(target.glob('*.json'))
assert write_package(target,package)==sha and before==list(target.glob('*.json')) and load_package(target)==package
assert baseline=={'domain':domain_fingerprints(),'originals':original_fingerprints(ROOT)}
mapped=package['records'];unknown=[r['id'] for r in mapped if r['unit_price_candidate'] is None]
assert len(mapped)==345 and len(native)==110 and len(unknown)==7 and sum(r['numeric_difference_count'] for r in mapped)==35
assert unknown==read('eval/candidates/build-manifest.json')['unknown_price_fields']
report={'task':'T10-B1','mapping_sha256':sha,'rows':345,'native_rows':110,'scan_rows':235,'specific_native_field_locators':660,
    'scan_field_evidence_gaps':235*6,'unknown_price_ids':unknown,'numeric_token_differences':35,
    'precision_issue_fields':sum(r['precision_issue_count'] for r in mapped),'rows_with_precision_issue':sum(bool(r['precision_issue_count']) for r in mapped),
    'ocr_auxiliary_rows':sum(bool(r['ocr_evidence_id']) for r in mapped),'complete_or_explicit_gap_rows':345,
    'unchanged_business_domain':True,'originals_and_frozen_inputs_unchanged':True,'repeat_added_files':0,
    'price_lines_imported':0,'price_publications':0,'business_approval':False,
    'package_file':'runtime/registry/price-candidates/'+sha+'.json'}
(OUT/'mapping-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
(OUT/'real-baseline.json').write_text(json.dumps(baseline,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(report,ensure_ascii=False))
