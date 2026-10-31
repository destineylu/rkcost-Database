"""Read-only, reproducible PDF/Excel workload audit. No OCR or Registry writes.

The output is an evidence report, never a price store used by the application.
Run with an online Registry snapshot and the existing machine catalog.
"""
import argparse,collections,csv,hashlib,json,re,sqlite3,sys
from pathlib import Path
from decimal import Decimal,InvalidOperation,localcontext,ROUND_HALF_UP
from types import SimpleNamespace

ROOT=Path(__file__).resolve().parents[2]
RULE='PDF-EXCEL-EFFECTIVE-AUDIT-v1'
CODE=re.compile(r'RK[-_ ]F[-_ ](?:[A-Z]{2,5})[-_ ]20(?:2[0-9])[-_ ]\d{2,4}',re.I)
NUM=re.compile(r'^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$')
SUMMARY=re.compile(r'^\s*(?:合计|小计|总计|总金额|汇总|subtotal|grand\s*total|total)\s*[:：]?\s*$',re.I)

def clean(value):return re.sub(r'\s+','',value or '').casefold()
def codes(value):return sorted({re.sub(r'[_ ]','-',s.upper()) for s in CODE.findall(value or '')})
def number(raw):
    if not isinstance(raw,str) or len(raw)>180 or not NUM.fullmatch(raw.strip()):return None
    try:v=Decimal(raw.strip().replace(',',''))
    except InvalidOperation:return None
    return v if v.is_finite() and abs(v)<Decimal('1e18') else None

def package(path):
    parts=str(path).replace('\\','/').split('/')
    for marker in ['融科2025-2026合同成本']:
        if marker in parts:parts=parts[parts.index(marker)+1:];break
    else:
        positions=[i for i,v in enumerate(parts) if v=='融科']
        if positions:parts=parts[positions[-1]+1:]
    # A source package is an inventory grouping hint, not version/supplier proof.
    if len(parts)<3:return ''
    if re.fullmatch(r'20\d\d年?',parts[1]) and len(parts)>=4:return '/'.join(parts[:3])
    return '/'.join(parts[:2])

def comparable(pdf,excel):
    """Independent dimensions; identity or amount proximity never implies equality."""
    pn=[number(pdf.get(k)) for k in ('qty','rate','amount')]
    en=[number(excel.get(k)) for k in ('qty','rate','amount')]
    return {'name':clean(pdf.get('item'))==clean(excel.get('item')) and bool(clean(pdf.get('item'))),
            'specification':clean(pdf.get('spec'))==clean(excel.get('spec')),
            'unit':clean(pdf.get('unit'))==clean(excel.get('unit')) and bool(clean(pdf.get('unit'))),
            'quantity':pn[0] is not None and pn[0]==en[0],
            'unit_price':pn[1] is not None and pn[1]==en[1],
            'amount':pn[2] is not None and pn[2]==en[2],
            'all_numeric_parseable':None not in pn+en}

def decision(*,dimensions,context,has_excel_source,source_inventory_verified,source_package_known,
             globally_matching_item,integrity,archive_proof=False):
    if archive_proof and integrity:return 'E','PROVEN_NONPRICE_OR_SAME_PHYSICAL_DUPLICATE'
    identity=all(context.get(k) is True for k in ['source_pair','supplier','contract_version','price_stage','pdf_row_truth'])
    if integrity and identity and dimensions.get('name') and dimensions.get('specification') and dimensions.get('unit'):
        if all(dimensions.get(k) for k in ['quantity','unit_price','amount']):return 'A','FULL_IDENTITY_AND_PRICE_VECTOR'
        if dimensions.get('all_numeric_parseable'):return 'C','PROVEN_SAME_CONTEXT_NUMERIC_CONFLICT'
    if integrity and source_inventory_verified and source_package_known and not has_excel_source and not globally_matching_item:
        return 'B','NO_EXCEL_IN_CURRENT_IDENTIFIED_PACKAGE_OR_CODE_SCOPE'
    return 'D','RELATION_OR_ROW_TRUTH_INSUFFICIENT'

def ro(path):
    c=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True);c.row_factory=sqlite3.Row;return c
def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def write_json(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf8')

def audit(snapshot,catalog,output):
    import os
    sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_web_test')
    import django;django.setup()
    from backend.core.validation import canonical_digest
    from backend.pricing.native_technical import inspect
    output.mkdir(parents=True,exist_ok=True)
    db,cat=ro(snapshot),ro(catalog)
    inventory_path=ROOT/'runtime/registry/data-completion/source-inventory.json'
    inventory=json.loads(inventory_path.read_text(encoding='utf8'))
    current={str(p.resolve()).casefold() for directory in [ROOT/'融科/融科',ROOT/'融科/融科2025-2026合同成本'] for p in directory.rglob('*') if p.is_file()}
    inventory_verified=current=={str(Path(v['path']).resolve()).casefold() for v in inventory}
    for f in inventory:
        p=Path(f['path']);stat=p.stat()
        inventory_verified &= (stat.st_size,stat.st_mtime_ns)==(f['bytes'],f['mtime_ns'])
    bysha=collections.defaultdict(list);bycode=collections.defaultdict(set);bypackage=collections.defaultdict(set)
    excel_files={}
    for f in inventory:
        bysha[f['sha256']].append(f)
        if f['suffix'].lower() in ['.xls','.xlsx','.xlsm']:
            excel_files[f['path']]=f
            for code in codes(f['path']):bycode[code].add(f['path'])
            bypackage[package(f['path'])].add(f['path'])
    source_meta={r['id']:dict(r) for r in db.execute('select * from core_nativeexcelsource')}
    aliases={r['left_key'].replace('-','') for r in db.execute("select left_key from core_priceevidencerelation where left_kind='PARTIAL' and relation='EXACT_DUPLICATE'")}
    candidates=[];native_counts=collections.Counter();native_issues=collections.Counter();native_clean=[];excel_technical=collections.Counter()
    for r in db.execute('select n.*,r.disposition,r.verified_rate_raw from core_nativeexcelpricecandidate n left join core_nativeexcelpriceresolution r on r.candidate_id=n.id'):
        d=dict(r);d['pk']=d['id'];d['source_columns']=json.loads(d['source_columns']);s=source_meta[d['source_id']]
        d['technical_resolution']=SimpleNamespace(disposition=d['disposition'],verified_rate_raw=d['verified_rate_raw']) if d['disposition'] else None
        result=inspect(SimpleNamespace(**d))
        if result['excluded']:native_counts['composition_excluded']+=1;continue
        native_counts['full']+=1;native_counts['pass' if result['ok'] else 'blocked']+=1
        for problem in result['issues']:native_issues[problem['kind']]+=1
        if result['ok']:native_clean.append(d['id'])
        candidates.append({'kind':'NATIVE','id':d['id'],'item':d['item_name'],'spec':d['specification'],'unit':d['unit'],'qty':d['quantity_raw'],
            'rate':d['verified_rate_raw'] if d['disposition']=='COLUMN_ALIGNED_ARITHMETIC' else d['unit_price_raw'],'amount':d['amount_raw'],
            'sha':s['source_sha256'],'path':str(Path(s['original_root'])/s['relative_path']),'sheet':d['worksheet'],'row':d['source_row'],
            'stage':s['document_stage_candidate'],'codes':codes(s['relative_path']+' '+s['contract_codes_candidate']),
            'technical_ok':result['ok'],'fingerprint':d['row_fingerprint']})
    partial_count=partial_alias=0
    for raw in db.execute('select * from core_nativeexcelpartialpriceevidence'):
        d=dict(raw);partial_count+=1
        if d['id'] in aliases:partial_alias+=1;continue
        s=source_meta[d['source_id']]
        candidates.append({'kind':'PARTIAL','id':d['id'],'item':d['item_name'],'spec':d['specification'],'unit':d['unit_raw'],'qty':d['quantity_raw'],
            'rate':d['unit_price_raw'],'amount':d['amount_raw'],'sha':s['source_sha256'],'path':str(Path(s['original_root'])/s['relative_path']),
            'sheet':d['worksheet'],'row':d['source_row'],'stage':s['document_stage_candidate'],'codes':codes(s['relative_path']+' '+s['contract_codes_candidate']),
            'technical_ok':False,'fingerprint':d['row_fingerprint']})
    native_locations={(v['sha'],v['sheet'],v['row']) for v in candidates if v['kind']=='NATIVE'}
    old_physical_overlap=0
    for r in db.execute('select * from core_excelpriceintake'):
        d=dict(r);s=SimpleNamespace(pk=d['id'],technical_resolution=None,unit=d['unit'],quantity_raw=d['quantity_raw'],unit_price_raw=d['unit_price_raw'],amount_raw=d['amount_raw'])
        checked=inspect(s);excel_technical['pass' if checked['ok'] else 'blocked']+=1
        overlap=(d['source_sha256'],d['worksheet'],d['original_row']) in native_locations
        old_physical_overlap+=overlap
        candidates.append({'kind':'EXCEL','id':d['id'],'item':d['item_name'],'spec':d['specification'],'unit':d['unit'],'qty':d['quantity_raw'],
            'rate':d['unit_price_raw'],'amount':d['amount_raw'],'sha':d['source_sha256'],'path':d['source_path'],'sheet':d['worksheet'],'row':d['original_row'],
            'stage':d['price_stage'],'codes':codes(d['source_path']),'technical_ok':checked['ok'],'fingerprint':d['source_fingerprint'] if 'source_fingerprint' in d else ''})
    code_name=collections.defaultdict(list);nameindex=collections.defaultdict(list);fileprices=collections.Counter()
    for v in candidates:
        nameindex[clean(v['item'])].append(v);fileprices[v['sha']]+=1
        for code in v['codes']:code_name[(code,clean(v['item']))].append(v)
    catalog_rows={('draft',r['draft_id']):dict(r) for r in cat.execute('select * from observations')}
    catalog_rows.update({('supplement',r['candidate_id']):dict(r) for r in cat.execute('select * from supplemental_candidates')})
    column_roles={r['draft_id']:dict(r) for r in cat.execute('select * from v42_native_comparative_column_roles')}
    old_relations={r['left_key'].replace('-',''):dict(r) for r in db.execute("select * from core_priceevidencerelation where left_kind='PDF'")}
    outcomes=collections.Counter();pending=collections.Counter();groups={};results=[];conflicts=[];pdf_numeric=collections.Counter();near=collections.Counter();seen_physical={}
    for raw in db.execute('select m.*,o.original_path,a.verified_sha256,a.size_bytes,a.storage_key,e.raw_observation from core_machinepriceintake m join core_sourceoccurrence o on o.id=m.occurrence_id join core_sourceasset a on a.id=o.asset_id join core_evidence e on e.id=m.evidence_id order by m.source_sha256,m.page,m.id'):
        d=dict(raw);raw_observation=json.loads(d['raw_observation']);catalog_row=catalog_rows.get((d['source_kind'],d['source_record_id']),{})
        fields={'item':d['item_name'],'spec':catalog_row.get('specification') or '', 'unit':d['unit_raw'],'qty':d['quantity_raw'],'rate':d['unit_price_raw'],'amount':d['amount_raw']}
        integrity=canonical_digest(raw_observation)==d['evidence_snapshot_sha256'] and d['verified_sha256']==d['source_sha256']
        catalog_equal=bool(catalog_row) and all(d[k]==catalog_row.get(v) for k,v in [('source_sha256','source_sha256'),('page','page'),('item_name','item_name'),('unit_raw','unit'),('quantity_raw','quantity'),('unit_price_raw','unit_price'),('amount_raw','amount')])
        integrity &= catalog_equal
        paths=bysha.get(d['source_sha256'],[]);pcodes=set(codes(d['group_key']+' '+d['original_path']))
        for f in paths:pcodes.update(codes(f['path']))
        packages={package(f['path']) for f in paths if package(f['path'])}
        related_files=set()
        for code in pcodes:related_files.update(bycode[code])
        for pack in packages:related_files.update(bypackage[pack])
        relevant={(v['kind'],v['id']):v for code in pcodes for v in code_name[(code,clean(fields['item']))]}
        for v in nameindex[clean(fields['item'])]:
            if v['path'] in related_files:relevant[(v['kind'],v['id'])]=v
        comparisons=[]
        for v in relevant.values():
            dim=comparable(fields,v)
            comparisons.append({'kind':v['kind'],'id':v['id'],'sha':v['sha'],'path':v['path'],'sheet':v['sheet'],'row':v['row'],
                'stage_candidate':v['stage'],'technical_ok':v['technical_ok'],'fingerprint':v['fingerprint'],'fields':{k:v[k] for k in ('item','spec','unit','qty','rate','amount')},'dimensions':dim})
        exact=[v for v in comparisons if all(v['dimensions'][k] for k in ['name','specification','unit','quantity','unit_price','amount'])]
        possible_numeric=[v for v in comparisons if all(v['dimensions'][k] for k in ['name','specification','unit','quantity','all_numeric_parseable']) and not all(v['dimensions'][k] for k in ['unit_price','amount'])]
        context={'source_pair':False,'supplier':False,'contract_version':False,'price_stage':False,'pdf_row_truth':raw_observation.get('source_row_truth_verified') is True}
        # Current Registry contains no confirmed PDF/native representation bindings.
        # Do not manufacture them from a directory, exact vector, or catalog flags.
        dimensions=exact[0]['dimensions'] if exact else possible_numeric[0]['dimensions'] if possible_numeric else {}
        global_item=bool(nameindex[clean(fields['item'])])
        cat_evidence=json.loads(catalog_row.get('evidence_json') or '{}')
        loc={k:cat_evidence.get(k) for k in ['table_index','row_index','group_index']}
        physical=(d['source_sha256'],d['page'],json.dumps(loc,sort_keys=True),json.dumps(fields,sort_keys=True,ensure_ascii=False))
        duplicate_of=seen_physical.get(physical) if d['source_kind']=='draft' and all(v is not None for v in loc.values()) else None
        if d['source_kind']=='draft' and all(v is not None for v in loc.values()):seen_physical.setdefault(physical,d['id'])
        archive=bool(SUMMARY.fullmatch(fields['item'] or '') or duplicate_of)
        category,reason=decision(dimensions=dimensions,context=context,has_excel_source=bool(related_files),source_inventory_verified=inventory_verified,
            source_package_known=bool(paths and packages),globally_matching_item=global_item,integrity=integrity,archive_proof=archive)
        outcomes[category]+=1
        num=[number(fields[k]) for k in ['qty','rate','amount']]
        if None not in num:
            with localcontext() as ctx:
                ctx.prec=80
                match=(num[0]*num[1]).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)==num[2].quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
            pdf_numeric['complete_numeric']+=1
            if match and num[0]>=0 and num[1]>0:pdf_numeric['arithmetic_positive']+=1
        else:pdf_numeric['incomplete_numeric']+=1
        if exact:near['exact_vector_but_identity_unproven']+=1
        if possible_numeric:near['parseable_same_item_numeric_difference_identity_unproven']+=1
        old=old_relations.get(d['id']);old_state=old['relation'] if old else ''
        if category=='D':
            sub='LEGACY_SUMMARY_HEURISTIC_UNPROVEN' if old_state=='NON_PRICE_OR_DUPLICATE_SUMMARY' else 'EXACT_VECTOR_IDENTITY_UNPROVEN' if exact else 'PARSEABLE_DIFFERENCE_IDENTITY_UNPROVEN' if possible_numeric else 'RELATED_EXCEL_NO_EXACT_LINE' if related_files else 'UNKEYED_OR_GLOBAL_ITEM_SOURCE_UNCERTAIN'
            pending[sub]+=1
        else:sub=reason
        item={'pdf_id':d['id'],'source_id':d['source_id'],'sha256':d['source_sha256'],'page':d['page'],'machine_kind':d['source_kind'],
            'record_id':d['source_record_id'],'original_path':d['original_path'],'catalog_specification':fields['spec'],'raw':fields,
            'evidence_sha256':d['evidence_snapshot_sha256'],'evidence_integrity':integrity,'category':category,'reason':reason,'subcategory':sub,
            'contract_code_candidates':sorted(pcodes),'packages':sorted(packages),'source_paths': [f['path'] for f in paths],
            'related_excel_files':sorted(related_files),'exact_line_candidates':len(exact),'parseable_difference_candidates':len(possible_numeric),
            'comparisons':comparisons,'context_confirmations':context,'legacy_relation':old_state,'legacy_relation_id':old['id'] if old else None,
            'legacy_claimed_candidate_count':json.loads(old['basis']).get('candidate_count',0) if old else 0,
            'column_role_evidence':column_roles.get(d['source_record_id']),'duplicate_of':duplicate_of,'business_approved':False}
        results.append(item)
        if old_state=='PDF_EXCEL_CONFLICT':conflicts.append(item)
        group=groups.setdefault(d['source_sha256'],{'sha256':d['source_sha256'],'source_id':d['source_id'],'path':d['original_path'],'codes':sorted(pcodes),'candidate_rows':0,'categories':collections.Counter(),'related_excel_files':sorted(related_files),'exact_vector_rows':0,'numeric_difference_leads':0})
        group['candidate_rows']+=1;group['categories'][category]+=1;group['exact_vector_rows']+=bool(exact);group['numeric_difference_leads']+=bool(possible_numeric)
    assert sum(outcomes.values())==len(results)==11601
    category_sources={key:{v['sha256'] for v in results if v['category']==key} for key in 'ABCDE'}
    summary={'rule':RULE,'pdf_total':len(results),'pdf_unique_sha256':len(groups),'categories':{k:outcomes[k] for k in 'ABCDE'},
        'four_way_reconciliation':{'A':outcomes['A'],'B':outcomes['B'],'C':outcomes['C'],'D_including_archive':outcomes['D']+outcomes['E']},
        'pending_subcategories':dict(pending),'relationship_leads':dict(near),'legacy_conflict_leads':len(conflicts),
        'legacy_conflict_recheck':{'parseable_difference':sum(bool(v['parseable_difference_candidates']) for v in conflicts),'exact_vector':sum(bool(v['exact_line_candidates']) for v in conflicts),'all_other':sum(not v['parseable_difference_candidates'] and not v['exact_line_candidates'] for v in conflicts)},
        'native':dict(native_counts),'native_independent_issues':dict(native_issues),'partial':{'raw':partial_count,'existing_exact_aliases':partial_alias,'after_existing_dedup':partial_count-partial_alias,'complete_price_qualification':False},
        'legacy_excel':{'raw':sum(excel_technical.values()),'technical':dict(excel_technical),'physical_location_overlap_native':old_physical_overlap},
        'pdf_numeric_for_test_only':dict(pdf_numeric),'formal_publications':db.execute('select count(*) from core_pricepublication').fetchone()[0],
        'confirmed_contract_versions':db.execute("select count(*) from core_contractversion where authority_state='confirmed' and applicability_confirmed=1").fetchone()[0],
        'inventory':{'files':len(inventory),'excel_paths':len(excel_files),'excel_unique_sha256':len({v['sha256'] for v in excel_files.values()}),'current_inventory_metadata_verified':bool(inventory_verified)},
        'snapshot_sha256':sha(snapshot),'catalog_sha256':sha(catalog),'inventory_sha256':sha(inventory_path),
        'business_approved':False,'formal_db_written':False,'ocr_executed':False,'application_modified':False,
        'B_scope':'Identified package and contract-code sources plus global exact item scan of CURRENT inventoried Excel; absence is bounded, not proof that an unindexed or renamed version cannot exist.',
        'not_all_pdf_candidates_are_manual_tasks':True,
        'category_distinct_pdf_counts':{k:len(v) for k,v in category_sources.items()},
        'category_source_overlap_B_D':len(category_sources['B']&category_sources['D']),
        'identity_dimensions_missing_for_exact_vectors':{k:sum(v['context_confirmations'][k] is not True for v in results if v['exact_line_candidates']) for k in ['source_pair','supplier','contract_version','price_stage','pdf_row_truth']},
        'independent_numeric_difference_leads_including_exact_alternatives':sum(bool(v['parseable_difference_candidates']) for v in results),
        'difference_only_without_any_exact_alternative':sum(bool(v['parseable_difference_candidates']) and not v['exact_line_candidates'] for v in results),
        'catalog_preliminary_caution':sum(bool(v['column_role_evidence']) for v in results),
        'B_incomplete_numeric':sum(any(v['raw'][k] is None for k in ['qty','rate','amount']) for v in results if v['category']=='B')}
    for name,data in [('summary.json',summary),('pdf-classification.json',results),('pdf-source-workload.json',list(groups.values())),('legacy-117-recheck.json',conflicts),('excel-source-details.json',candidates)]:write_json(output/name,data)
    columns=['pdf_id','source_id','sha256','page','category','subcategory','legacy_relation','exact_line_candidates','parseable_difference_candidates','original_path']
    with (output/'PDF逐条分类对账.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader()
        for row in results:writer.writerow({k:row[k] for k in columns})
    with (output/'PDF按来源集中工作量.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        fields=['source_id','sha256','codes','candidate_rows','B','D','exact_vector_rows','numeric_difference_leads','related_excel_files','path']
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        for row in groups.values():
            writer.writerow({**{k:row[k] for k in fields if k not in ('B','D','codes','related_excel_files')},
                'B':row['categories']['B'],'D':row['categories']['D'],'codes':' / '.join(row['codes']),'related_excel_files':'\n'.join(row['related_excel_files'])})
    print(json.dumps(summary,ensure_ascii=True));db.close();cat.close()
    return summary

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--snapshot',type=Path,required=True);parser.add_argument('--catalog',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();audit(args.snapshot,args.catalog,args.output)
