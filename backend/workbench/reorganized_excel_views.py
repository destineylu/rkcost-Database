"""Authorized read-only UI for newly reorganized, unapproved Excel corpus.

This is a catalog of source files, NOT a historical price publication.
"""
import csv,json
from pathlib import Path
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET
from django.shortcuts import render
from django.http import Http404
from django.db.models import Count
from backend.core.models import NativeExcelSource, NativeExcelPriceCandidate, NativeExcelPartialPriceEvidence

ROOT=Path(__file__).resolve().parents[2]/'runtime/registry/reorganized_2025_2026_excel'
QUEUE=ROOT/'excel-stage-review-queue.csv'
STAGES=[
 ('CONTRACT_ATTACHMENT','合同阶段附件候选'),
 ('QUOTATION','报价候选'),('BID_SUBMISSION','投标人报价'),
 ('TENDER_BASE','招标基准清单'),('BID_COMPARISON','清标/评标对比'),
 ('SUPPLEMENT','补充协议'),('CHANGE','设计/清单变更'),
 ('SETTLEMENT','结算材料'),('BUDGET','预算/测算'),
 ('OTHER','其他待归类')]
def protect(request):
 if settings.WORKBENCH_MODE!='registry' or not request.user.has_perm('core.view_excelpriceintake'):
  raise PermissionDenied('没有电子Excel来源清单访问权限')

@require_GET
@login_required
def index(request):
 protect(request)
 if not QUEUE.exists():raise Http404('没有生成原始Excel目录索引')
 with QUEUE.open('r',encoding='utf-8-sig',newline='') as f:
  rows=list(csv.DictReader(f))
 raw_query=request.GET.get('q','').strip()[:100]
 status=request.GET.get('stage','').strip()[:60]
 relation=request.GET.get('relation','').strip()
 if status and status not in dict(STAGES):status=''
 if relation not in ('all','new','previous','duplicate'):relation='all'
 if raw_query:
  q=raw_query.casefold()
  rows=[r for r in rows if q in (
       r['relative_path']+' '+r['project_group']+' '+r['contract_codes']+
       ' '+r['worksheet_names']+' '+r['previous_source_ids']).casefold()]
 if status:rows=[r for r in rows if r['working_stage']==status]
 if relation=='new':rows=[r for r in rows if not r['previous_source_ids']]
 if relation=='previous':rows=[r for r in rows if r['previous_source_ids']]
 if relation=='duplicate':rows=[r for r in rows if r['duplicate_hash_group']]
 sources={x.relative_path:x for x in NativeExcelSource.objects.all()}
 counts={x['source_id']:x['n'] for x in NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').values('source_id').annotate(n=Count('id'))}
 partial_counts={x['source_id']:x['n'] for x in NativeExcelPartialPriceEvidence.objects.values('source_id').annotate(n=Count('id'))}
 for row in rows:
  source=sources.get(row['relative_path'])
  row['native_source_id']=source.pk if source else None
  row['native_rows_count']=counts.get(source.pk,0) if source else 0
  row['partial_rows_count']=partial_counts.get(source.pk,0) if source else 0
  row['stage_label']=dict(STAGES).get(row['working_stage'],'待归类')
  row['has_previous']=bool(row['previous_source_ids'])
  row['has_duplicate']=bool(row['duplicate_hash_group'])
 page=Paginator(rows,30).get_page(request.GET.get('page'))
 summary=json.loads((ROOT/'inventory-summary.json').read_text(encoding='utf8'))
 params=request.GET.copy();params.pop('page',None)
 return render(request,'workbench/reorganized_excel_catalog.html',{
    'nav':'reorganized_excel','page':page,'stages':STAGES,
    'filters':{'q':raw_query,'stage':status,'relation':relation},
    'summary':summary,'page_query':params.urlencode(),
    'current_count':len(rows),'is_read_only':True})

@require_GET
@login_required
def pilot_ac(request):
 protect(request)
 path=ROOT/'pilot_RK-F-GC-2025-077_AC_structure.json'
 if not path.is_file():raise Http404
 item=json.loads(path.read_text(encoding='utf8'))
 grouped={}
 for r in item['source_rows']:
  grouped.setdefault(r['building'],[]).append(r)
 return render(request,'workbench/reorganized_excel_pilot_ac.html',{
     'nav':'reorganized_excel','pilot':item,'grouped':grouped,
     'pilot_code':item['pilot_code']})
