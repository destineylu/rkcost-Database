"""Evidence-led, immutable nine-workbook monetary anomaly triage.

Rules:
- Exclude ALL cost-component analysis sheet rows from the main BOQ browse, even
  rows where an incidental multiply looked correct.
- For two complex pricing sheets, verify the FINAL adjusted unit-price column
  11 on each affected original row, requiring arithmetic within one cent.
- Keep the other four genuinely discrepant lines untouched for business review.
Not a contract audit, zero formal price publication.
"""
from pathlib import Path
import sys,os,json,hashlib,csv
from collections import Counter
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django;django.setup()
from django.db import transaction
from backend.core.models import NativeExcelPriceCandidate,NativeExcelPriceResolution, PricePublication
from scripts.ingest_native_reorganized_excel import iter_workbook,SOURCE_ROOT,sha_file,number
OUT=ROOT/'runtime/registry/reorganized_2025_2026_excel/native_ingest'
ANALYSIS_WORDS=('综合单价分析','单价组成','费用分析','成本组成','综合单价组成','单价分析','price analysis','rate analysis')
def make(record, disposition, rate='', column=None, heading='',reason='',rule=''):
    payload={'candidate_id':str(record.id),'source_sha256':record.source.source_sha256,
             'worksheet':record.worksheet,'physical_row':record.source_row,
             'original_candidate_fingerprint':record.row_fingerprint,
             'disposition':disposition,'corrected_rate':rate,'column':column,
             'heading':heading,'reason':reason,'rule_id':rule}
    digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode('utf8')).hexdigest()
    return dict(candidate=record,disposition=disposition,verified_rate_raw=rate,
                verified_rate_column=column,verified_amount_check='MONEY_MATCH' if rate else '',
                source_sheet_heading=heading[:300],reason=reason,rule_id=rule,
                evidence_sha256=digest,technical_only=True)
def main():
    sources=NativeExcelPriceCandidate.objects.filter(amount_check='MONEY_MISMATCH_REVIEW').values_list('source_id',flat=True).distinct()
    bad_sources=list(sources)
    assert len(bad_sources)==9, 'baseline changed; explicit reconciliation needed'
    initial=PricePublication.objects.count()
    candidates=list(NativeExcelPriceCandidate.objects.filter(source_id__in=bad_sources).select_related('source'))
    bysrc={}
    for rec in candidates:bysrc.setdefault(rec.source_id,[]).append(rec)
    results=[];exception_rows=[];validated=[]
    for sid,records in bysrc.items():
        source=records[0].source
        path=SOURCE_ROOT/source.relative_path
        assert sha_file(path)==source.source_sha256, 'Source file changed'
        component=[r for r in records if any(p in r.worksheet.lower() for p in ANALYSIS_WORDS)]
        regular=[r for r in records if r not in component]
        corrected=[]
        if '附件5 合同预算.xlsx' in source.relative_path and '中庭绿植' in source.relative_path:
            assert len(regular)==156
            rule='R1_FINAL_COMPOSITE_PRICE_COL_11'
            corrected=regular
        elif '合同价清单.xlsx' in source.relative_path and '柴油发电机组' in source.relative_path:
            assert len(regular)==8
            rule='R2_FINAL_EX_TAX_PRICE_COL_11'
            corrected=regular
        else:rule=''
        if not corrected:
            exception_rows.extend(r for r in regular if r.amount_check=='MONEY_MISMATCH_REVIEW')
        verify_map={}
        if corrected:
            sheetrows={}
            for r in corrected:sheetrows.setdefault(r.worksheet,{})[r.source_row]=r
            for sheet,rawrows,error in iter_workbook(path):
                if error:raise RuntimeError(f'Sheet read failed {sheet}: {error}')
                targets=sheetrows.get(sheet,{})
                if not targets:continue
                seen=set();highest=max(targets)
                for ix,values in rawrows:
                    if ix in targets:
                        item=targets[ix]
                        assert len(values)>=11
                        candidate=number(values[10])
                        quantity=number(item.quantity_raw)
                        original_amount=number(item.amount_raw)
                        if candidate is None or quantity is None or original_amount is None:
                            raise RuntimeError('A selected fixed-price cell cannot be validated')
                        calc=(candidate*quantity).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                        if abs(calc-original_amount)>Decimal('.01'):
                            raise RuntimeError(f'Corrected price is not consistent: {source.relative_path} {sheet}!{ix}: {calc} != {original_amount}')
                        if candidate==number(item.unit_price_raw):raise RuntimeError('No change in selected original field')
                        verify_map[(sheet,ix)]=(str(values[10]),calc)
                        seen.add(ix)
                    if ix>highest:break
                if seen!=set(targets):raise RuntimeError('Missing frozen source row after re-read')
            if len(verify_map)!=len(corrected):
                raise RuntimeError('Correction coverage incomplete')
        with transaction.atomic():
            for r in component:
                data=make(r,'COST_ANALYSIS_NOT_BOQ',
                     reason='原工作表标题明确为综合单价分析/组成；计量数量和合价为单价成本分项，不属于主合同工程量清单，不得在价格搜索中按主清单使用',
                     rule='R0_SOURCE_SHEET_COST_ANALYSIS')
                existing=NativeExcelPriceResolution.objects.filter(candidate=r).first()
                if existing:
                    if existing.evidence_sha256!=data['evidence_sha256']:raise RuntimeError('Resolution conflict')
                else:NativeExcelPriceResolution.objects.create(**data)
            for r in corrected:
                rate,calc=verify_map[(r.worksheet,r.source_row)]
                desc='取原工作表第11列的最终综合单价（而非第6/8列成本组成单价）；逐条数量×该列价格与第12列原合价复核到分一致。价格性质仍待业务核准'
                data=make(r,'COLUMN_ALIGNED_ARITHMETIC',rate=rate,column=11,
                    heading=('综合单价（不含增值税）' if '中庭绿植' in source.relative_path else '除税单价（含管理费等组成）'),
                    reason=desc,rule=rule)
                existing=NativeExcelPriceResolution.objects.filter(candidate=r).first()
                if existing:
                    if existing.evidence_sha256!=data['evidence_sha256']:raise RuntimeError('Resolution conflict')
                else:NativeExcelPriceResolution.objects.create(**data)
                validated.append(r)
        results.append({'source_path':source.relative_path,
                       'raw_bad':sum(r.amount_check=='MONEY_MISMATCH_REVIEW' for r in records),
                       'component_rows_excluded':len(component),
                       'component_bad_in_original':sum(r.amount_check=='MONEY_MISMATCH_REVIEW' for r in component),
                       'corrected_price_rows':len(corrected),
                       'unresolved_original_amount_rows':sum(r.amount_check=='MONEY_MISMATCH_REVIEW' for r in regular if r not in corrected)})
    assert sum(x['component_rows_excluded'] for x in results)==600
    assert sum(x['component_bad_in_original'] for x in results)==215
    assert sum(x['corrected_price_rows'] for x in results)==164
    assert sum(x['unresolved_original_amount_rows'] for x in results)==4
    assert len(exception_rows)==4
    assert PricePublication.objects.count()==initial
    assert NativeExcelPriceResolution.objects.filter(candidate__source_id__in=bad_sources).count()==764
    # Some other workbooks contain zero-mismatch cost-analysis sheets; quarantine
    # them by their 4.8-cost-analysis column structure too.
    cost_analysis_columns={'name':2,'unit':8,'quantity':10,'rate':13,'amount':14,'spec':2}
    with transaction.atomic():
        for row in NativeExcelPriceCandidate.objects.select_related('source').filter(worksheet__startswith='4.8'):
            if row.source_columns!=cost_analysis_columns:continue
            if NativeExcelPriceResolution.objects.filter(candidate=row).exists():continue
            NativeExcelPriceResolution.objects.create(**make(row,'COST_ANALYSIS_NOT_BOQ',
                reason='4.8 综合单价分析表，成本组成数字不是主合同清单的工程量与合价',
                rule='R0_SOURCE_SHEET_COST_ANALYSIS_ADDITIONAL'))
    assert NativeExcelPriceResolution.objects.filter(disposition='COST_ANALYSIS_NOT_BOQ').count()==630
    unresolved=[]
    for x in exception_rows:
        unresolved.append({'source':x.source.relative_path,'sheet':x.worksheet,
         'row':x.source_row,'name':x.item_name,'quantity':x.quantity_raw,
         'old_rate':x.unit_price_raw,'source_amount':x.amount_raw,
         'calculated_amount':x.recomputed_amount,'reason':'原电子表格的合价与当前映射单价×数量不一致，需业务或原表确认'})
    columns=list(unresolved[0])
    with (OUT/'nine-files-remaining-4-business-anomalies.csv').open('w',encoding='utf-8-sig',newline='') as f:
        cw=csv.DictWriter(f,fieldnames=columns);cw.writeheader();cw.writerows(unresolved)
    report={'status':'NINE_WORKBOOK_ANOMALIES_TECHNICAL_TRIAGE','timestamp':__import__('datetime').datetime.now(__import__('datetime').timezone.utc).isoformat(),
      'original_mismatches':383,'sources_checked':9,'technical_excluded_component_rows_all':600,
      'component_false_mismatch':215,'verified_aligned_final_price_rows':164,'remaining_business_mismatches':4,
      'original_candidate_rows_preserved':NativeExcelPriceCandidate.objects.count(),
      'formal_published_prices':PricePublication.objects.count(),
      'price_corrections_are_technical_only_not_business_approval':True,'files':results}
    (OUT/'nine-files-technical-resolution.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print('NINE_FILE_TRIAGE',json.dumps({k:v for k,v in report.items() if k!='files'},ensure_ascii=True),flush=True)
if __name__=='__main__':main()
