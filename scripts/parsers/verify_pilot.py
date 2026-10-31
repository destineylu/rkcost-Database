"""Independent reader/candidate comparisons and source-integrity checks; read-only DB."""
import hashlib
import json
import os
from pathlib import Path
import sys
import zipfile
import xml.etree.ElementTree as ET
from decimal import Decimal
from collections import Counter
from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from backend.core.models import ExtractionSnapshot,Evidence,SourceOccurrence,PricePublication,PriceRevision,SourceGrant
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,beneath,digest_stream

checks=[]
def check(name,condition):
    checks.append({'name':name,'passed':bool(condition)})
    if not condition:raise AssertionError(name)

manifest=json.loads((ROOT/'data/parsers/pilot-manifest.json').read_text(encoding='utf8'))
pilot=json.loads((ROOT/'docs/parsers/pilot-verification.json').read_text(encoding='utf8'))
baseline=json.loads((ROOT/'docs/parsers/reader-baseline.json').read_text(encoding='utf8'))
schema=json.loads((ROOT/'docs/parsers/extraction-schema.json').read_text(encoding='utf8'))
Draft202012Validator.check_schema(schema);validator=Draft202012Validator(schema)
storage=LocalStorage(ROOT/'runtime/registry/evidence')
snapshots={}
for report in pilot['sources']:
    snap=ExtractionSnapshot.objects.get(pk=report['snapshot_id'])
    check('payload hash '+report['source_id'],canonical_digest(snap.payload)==snap.payload_sha256==report['payload_sha256'])
    validator.validate(snap.payload);check('schema '+report['source_id'],True)
    check('no business approval '+report['source_id'],snap.payload['business_approved'] is False)
    snapshots[report['source_id']]=snap
for record in manifest['records']:
    with beneath(ROOT,record['path']).open('rb') as stream:
        check('original fingerprint '+record['id'],digest_stream(stream)==(record['sha256'],record['bytes']))
    with storage.open_verified(storage.key(record['sha256']),record['sha256'],record['bytes']):pass
    check('controlled fingerprint '+record['id'],True)

reader_cells=0
lexical_cells=0
native_cell_blanks_collapsed_by_reader=[]
for sid,reference in baseline['sources'].items():
    data=snapshots[sid].payload['data']
    if 'sheets' in reference:
        check('all sheet names/order/states '+sid,[(s['name'],s['state']) for s in reference['sheets']]==[(s['name'],s['state']) for s in data['sheets']])
        for expected,actual in zip(reference['sheets'],data['sheets']):
            check('merges preserved '+sid+' '+actual['name'],set(expected['merged_ranges'])==set(actual['merged_ranges']))
            actual_cells={c['coordinate']:c for r in actual['rows'] for c in r['cells'].values()}
            # Independent physical XML read: semantic float equivalence below is
            # never used as proof of lexical preservation or monetary precision.
            source=next(r for r in manifest['records'] if r['id']==sid)
            with zipfile.ZipFile(beneath(ROOT,source['path'])) as archive:
                xml=ET.fromstring(archive.read(actual['part']))
            ns='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
            physical=xml.findall('.//'+ns+'sheetData/'+ns+'row/'+ns+'c')
            check('all physical cells preserved '+sid+' '+actual['name'],len(physical)==len(actual_cells))
            for element in physical:
                got=actual_cells[element.get('r')];v=element.find(ns+'v');f=element.find(ns+'f')
                check('XML literal '+sid+' '+actual['name']+'!'+element.get('r'),
                      got['raw_value']==(v.text if v is not None else None) and
                      got['value_element_present']==(v is not None) and got['attributes_raw']==dict(element.attrib) and
                      (got['formula'] is None)==(f is None) and
                      (f is None or (got['formula']['text_raw']==f.text and got['formula']['attributes_raw']==dict(f.attrib))))
                lexical_cells+=1
            for coord,ref in expected['cells'].items():
                got=actual_cells[coord];value=got['value']
                if ref['kind'] in ['number','date_serial']:
                    equal=Decimal(str(float(value)))==Decimal(ref['value'])
                else:equal=value==ref['value']
                check('independent saved value '+sid+' '+actual['name']+'!'+coord,equal)
                check('number format '+sid+' '+actual['name']+'!'+coord,got['number_format']==ref['number_format'])
                reader_cells+=1
            for coord,got in actual_cells.items():
                if coord not in expected['cells'] and got['value'] not in [None,'']:
                    check('nonempty cell not lost by reader '+sid+'!'+coord,False)
                if coord not in expected['cells'] and got['cache_state']=='empty_string':
                    native_cell_blanks_collapsed_by_reader.append({'source_id':sid,'worksheet':actual['name'],'coordinate':coord})
    else:
        check('DOCX body paragraph text/order '+sid,[b['text'] for b in data['body'] if b['kind']=='paragraph']==reference['body_paragraphs'])

rows=json.loads((ROOT/'eval/candidates/price-records.json').read_text(encoding='utf8'))
native_rows=[r for r in rows if r['text_kind']=='original_saved_excel_cells']
field_comparisons=[]
precision_differences=[]
for row in native_rows:
    original=row.get('source_fact',row);sid=row['evidence']['source_id'];data=snapshots[sid].payload['data']
    sheet=next(s for s in data['sheets'] if s['name']==original['worksheet'])
    cells={c['coordinate']:c for r in sheet['rows'] for c in r['cells'].values()}
    locators={};exact_fields=0
    for letter,field in zip('CDEFGH',['name','specification','unit_raw','quantity_raw','unit_price_raw','amount_raw']):
        coord=f"{letter}{original['row']}";got=cells.get(coord,{'value':None})['value'];expected=row[field]
        equal=got==expected
        if letter in 'FGH' and got is not None and expected is not None:equal=Decimal(got)==Decimal(expected)
        semantic_equal=equal
        if not equal and letter in 'FGH' and got is not None and expected is not None:
            semantic_equal=float(got)==float(expected)
            precision_differences.append({'candidate_id':row['id'],'source_id':sid,'field':field,
                'worksheet':sheet['name'],'coordinate':coord,'original_xml_token':got,
                'previous_candidate_reader_text':expected,'same_binary_float_reader_value':semantic_equal,
                'decision':'preserve_both_do_not_round_or_publish','business_confirmed':False})
        exact_fields+=int(equal)
        check('native candidate semantic field '+row['id']+':'+field,semantic_equal)
        locators[field]={'kind':'excel','worksheet':sheet['name'],'cell_range':coord}
    proof=next(e for e in Evidence.objects.filter(occurrence=snapshots[sid].occurrence,extraction_version=snapshots[sid].parser_version)
               if e.raw_observation['payload_pointer'].startswith('/data/sheets/') and
               e.locator['worksheet']==sheet['name'] and e.locator['cell_range'].split(':')[0].rstrip('0123456789') and
               int(''.join(c for c in e.locator['cell_range'].split(':')[0] if c.isdigit()))==original['row'])
    field_comparisons.append({'candidate_id':row['id'],'source_id':sid,'snapshot_id':str(snapshots[sid].id),
        'row_evidence_id':str(proof.id),'field_locators':locators,'exact_equal_fields':exact_fields,
        'all_six_fields_reader_semantically_equal':True,'business_approved':False})
check('110 native rows compared',len(native_rows)==110)
f568=snapshots['F0568'].payload['data']
formulas=[c for s in f568['sheets'] for row in s['rows'] for c in row['cells'].values() if c.get('formula')]
states=Counter(c['cache_state'] for c in formulas)
check('F0568 420 formulas',len(formulas)==420)
check('F0568 263 explicit saved empty strings, not missing caches',states=={'empty_string':263,'present':157})
check('F0568 387 shared formula instances reference masters',sum(bool(c['formula'].get('shared_master')) for c in formulas)==387)
scaffold_sheet=next(s for s in snapshots['F2219'].payload['data']['sheets'] if s['name'].startswith('4.7'))
scaffold_cells={c['coordinate']:c for r in scaffold_sheet['rows'] for c in r['cells'].values()}
check('missing scaffold price stays null',scaffold_cells.get('G35',{'value':None})['value'] is None)
check('legacy XLS marked partial',snapshots['F0040'].state=='partial')
check('legacy DOC marked unsupported',snapshots['F0002'].state=='unsupported')
check('no prices/publications/grants manufactured',PriceRevision.objects.count()==PricePublication.objects.count()==SourceGrant.objects.count()==0)
(ROOT/'data/parsers/native-row-evidence.json').write_text(json.dumps(field_comparisons,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
(ROOT/'docs/parsers/numeric-token-differences.json').write_text(json.dumps(precision_differences,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
result={'task':'T07','checks_passed':len(checks),'checks':checks,'independent_native_sources':len(baseline['sources']),
    'independent_nonempty_cells_compared':reader_cells,'physical_XML_cells_checked':lexical_cells,
    'native_candidate_rows':len(native_rows),'native_candidate_fields':len(native_rows)*6,
    'candidate_fields_exactly_equal':sum(r['exact_equal_fields'] for r in field_comparisons),
    'candidate_numeric_tokens_differ_from_previous_reader_text':len(precision_differences),
    'numeric_normalization_policy_approved':False,
    'F0568_formula_count':len(formulas),'F0568_formula_cache_states':dict(states),'F0568_shared_formula_instances':387,
    'empty_string_formula_cells_collapsed_by_independent_reader':len(native_cell_blanks_collapsed_by_reader),
    'schema_valid_snapshots':len(snapshots),'original_and_copy_pairs_verified':len(manifest['records']),
    'real_approved_prices':0,'PostgreSQL_executed':False,'legacy_word_conversion_verified':False,
    'input_sha256':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in ['eval/candidates/price-records.json','eval/candidates/build-manifest.json','docs/parsers/reader-baseline.json','data/parsers/pilot-manifest.json']}}
(ROOT/'docs/parsers/verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k not in ['checks','input_sha256']},ensure_ascii=False))
