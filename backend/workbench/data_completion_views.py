import json
from pathlib import Path
from collections import Counter
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET
from django.core.paginator import Paginator
from django.shortcuts import render
from django.http import HttpResponse
from backend.analysis.services import authorize

@login_required
@require_GET
def index(request):
    authorize(request.user)
    root=Path(settings.WORKBENCH_ROOT)/'data-completion'
    source=root/'main-coverage.json';summary_path=root/'main-summary.json'
    rows=json.loads(source.read_text(encoding='utf-8')) if source.exists() else []
    summary=json.loads(summary_path.read_text(encoding='utf-8')) if summary_path.exists() else {}
    residual_path=root/'main-residual-recovery.json'
    residual=json.loads(residual_path.read_text(encoding='utf-8')) if residual_path.exists() else {}
    continued_root=root.parent/'data-completion-continued'
    continued_path=continued_root/'main-recovery.json'
    continued=json.loads(continued_path.read_text(encoding='utf-8')) if continued_path.exists() else {}
    if summary:
        summary['new_partial_evidence_total']=summary['after']['NativeExcelPartialPriceEvidence']-summary['before']['NativeExcelPartialPriceEvidence']+residual.get('new_partial_rows',0)+continued.get('new_partial_rows',0)
    labels={'EXTRACTED_PENDING_BUSINESS_REVIEW':'已提取价格，待合同及业务确认','REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW':'原件已登记，尚无可靠价格明细',
        'PDF_EXISTING_EVIDENCE_OR_UNEXTRACTED_NO_NEW_OCR':'沿用既有PDF证据；未执行新OCR','CONTRACT_SOURCE_IDENTITY_PENDING':'合同原件已登记，签署及身份待确认',
        'ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED':'压缩容器已登记，内部成员未展开','SPECIALIST_FORMAT_REGISTERED_NOT_PARSED':'专用格式已登记，尚未解析',
        'TEMP_OR_BACKUP_SOURCE_NOT_PRICE':'临时或备份文件，不作为价格','TEMPORARY_OFFICE_LOCK_FILE_NOT_PRICE':'Office锁文件，不作为价格',
        'SUPPORTING_ATTACHMENT_REGISTERED_NOT_PRICE_APPROVED':'附件来源已登记，不代表价格批准'}
    pending_labels={'NO_RECOGNIZED_UNIT_RATE_HEADER_NONPRICE_OR_LAYOUT_REVIEW':'未识别单价表头：非价格或特殊版式待核',
        'RATE_HEADER_WITHOUT_NONZERO_SAVED_RATE_TEMPLATE_OR_ZERO_REVIEW':'有单价表头但无非零缓存单价：模板/零价待核',
        'RECOVERED_RATE_EVIDENCE_REVIEW':'已补提原格价格；价格组成、税费及适用范围待核',
        'TEXT_RATE_RULE_REVIEW':'文本计价条款待确认','UNRESOLVED_PRICE_LAYOUT':'仍有价格版式线索待核',
        'BLANK_OR_ZERO_RATE_TEMPLATE':'已核查：空价或零价模板','SUPPORTING_NONPRICE_DOCUMENT':'已核查：技术/数量/澄清等辅助资料',
        'SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE':'已核查：汇总金额或总额费用，不能当单价',
        'SOURCE_CONTEXT_REVIEW':'已核查原格，单价行义待集中核实'}
    for row in rows:
        row['status_label']=labels.get(row['technical_status'],row['technical_status'])
        row['pending_label']=pending_labels.get(row.get('pending_classification'),'')
    q=request.GET.get('q','').strip()[:150];kind=request.GET.get('kind','');status=request.GET.get('status','')
    if q:rows=[r for r in rows if q.casefold() in r['path'].casefold()]
    if kind=='excel':rows=[r for r in rows if r['suffix'] in ('.xls','.xlsx','.xlsm')]
    elif kind=='pending':rows=[r for r in rows if r['technical_status']=='REGISTERED_NO_RELIABLE_PRICE_ROWS_REVIEW']
    elif kind=='clues':rows=[r for r in rows if r.get('pending_classification') in ('TEXT_RATE_RULE_REVIEW','UNRESOLVED_PRICE_LAYOUT','SOURCE_CONTEXT_REVIEW')]
    elif kind=='specialist':rows=[r for r in rows if r['technical_status'] in ('SPECIALIST_FORMAT_REGISTERED_NOT_PARSED','ARCHIVE_CONTAINER_REGISTERED_MEMBERS_NOT_EXTRACTED')]
    if request.GET.get('export')=='xlsx':
        from .unified_price_views import workbook_bytes
        data=workbook_bytes(([r['path'],r['sha256'],r['suffix'],r['registry_present'],r['technical_status'],r['native_complete_rows'],r['partial_rows'],r['legacy_excel_rows'],r['pdf_rows'],'未业务批准',r['pending_label'],r.get('classification_reason','')] for r in rows),
            ['原始文件路径','SHA256','格式','来源已登记','技术状态','同内容原生完整行','同内容缺字段行','同内容旧Excel行','同内容PDF行','业务状态','原生核查分类','核查依据及限制'])
        response=HttpResponse(data,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');response['Content-Disposition']='attachment; filename="source-ingestion-coverage.xlsx"';return response
    return render(request,'workbench/business/data_completion.html',{'summary':summary,'page':Paginator(rows,40).get_page(request.GET.get('page')),'filters':request.GET,'nav':'review_center'})
