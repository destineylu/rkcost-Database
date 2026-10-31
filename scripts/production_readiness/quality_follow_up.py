"""Targeted rechecks of existing issue evidence, never OCR, import or resolve."""
import os,sys,json,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
from scripts.ingest_native_reorganized_excel import load_workbook,iter_workbook,text
OUT=ROOT/'runtime/registry/production-readiness';old=json.loads((ROOT/'runtime/registry/business-phase/quality-review.json').read_text(encoding='utf8'))
hashes={};details=[]
def check(path,expected):
    path=Path(path)
    if str(path) not in hashes:
        actual=hashlib.sha256(path.read_bytes()).hexdigest();hashes[str(path)]={'expected':expected,'actual':actual,'matches':actual==expected}
    return hashes[str(path)]['matches']
for item in old['amount_disagreements']['records']:
    path=Path(item['path']);current={'candidate_id':item['candidate_id'],'path':str(path),'sheet':item['sheet'],'row':item['row'],'hash_matches':check(path,item['sha256']),'cells':[],'business_resolved':False}
    if path.suffix.lower()!='.xls':
        formula=load_workbook(path,read_only=True,data_only=False,keep_links=False);cached=load_workbook(path,read_only=True,data_only=True,keep_links=False)
        for field,col in item['original_columns'].items():
            if not isinstance(col,int):continue
            raw=formula[item['sheet']].cell(item['row'],col);saved=cached[item['sheet']].cell(item['row'],col)
            current['cells'].append({'role':field,'coordinate':raw.coordinate,'formula_or_literal':str(raw.value),'saved_value':str(saved.value),'formula':raw.data_type=='f'})
        formula.close();cached.close()
    else:
        for sheet,stream,error in iter_workbook(path):
            if stream and sheet==item['sheet']:
                for row,values in stream:
                    if row==item['row']:current['saved_row_values']=[text(v) for v in values];break
        current['limitation']='旧xls公式表达式无法用当前读取器取得；仅核查保存值，不猜测公式'
    details.append(current)
cross=[]
for item in old['pdf_excel_conflicts']['records']:
    peers=[]
    for source in item['trustworthy_native_source_candidates']:
        path=ROOT/'融科/融科2025-2026合同成本'/source['path']
        peers.append({'candidate_id':source['candidate_id'],'sheet':source['sheet'],'row':source['row'],'path':str(path),'current_hash_matches':check(path,source['sha256'])})
    cross.append({'relation_id':item['relation_id'],'new_excel_candidates':peers,'pdf_signature_difference_resolved':False,'pdf_reocr':False})
priority=json.loads((OUT/'19份价格线索复核.json').read_text(encoding='utf8'))
framework=json.loads((OUT/'首批合同审核材料.json').read_text(encoding='utf8'))['selected'][-1]
result={'amount_rows_rechecked':len(details),'amount_details':details,'pdf_relations_rechecked':len(cross),'pdf_relations':cross,'source_hash_checks':hashes,'all_checked_hashes_match':all(x['matches'] for x in hashes.values()),'priority19_price_clue_rows':sum(len(x['price_clues']) for x in priority),'priority19_files_with_clues':sum(bool(x['price_clues']) for x in priority),'priority19_missing_field_role_counts':{k:sum(k in c['missing_header_roles'] for p in priority for c in p['price_clues']) for k in ['name','unit','qty','amount']},'framework_086_saved_rate_rows':len(framework['framework_unit_rate_clues']),'framework_086_component_sums_matching':sum(x['component_sum_matches'] for x in framework['framework_unit_rate_clues']),'no_price_reimport':True,'no_issue_auto_resolution':True}
(OUT/'targeted-quality-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps({k:v for k,v in result.items() if k not in ['amount_details','pdf_relations','source_hash_checks']},ensure_ascii=False))
