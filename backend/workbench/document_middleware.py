"""Fail-closed bridge for legacy URLs while using the same existing workbench."""
from contextvars import ContextVar
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.core.exceptions import PermissionDenied
from django.contrib.auth.views import redirect_to_login
from . import document_access as access

current_actor = ContextVar('document_actor', default=None)
current_action = ContextVar('document_action', default='copy')

class DocumentPermissionsMiddleware:
    def __init__(self, get_response):
        self.get_response=get_response

    def __call__(self, request):
        if not access.enabled():
            return self.get_response(request)
        actor=access.fresh(request.user)
        if actor:
            request.user=actor
        mode='export' if request.GET.get('export') or 'export' in request.path else 'copy'
        actor_token=current_actor.set(actor)
        action_token=current_action.set(mode)
        try:
            response=self.get_response(request)
            # No legacy response can quietly emit an attachment for a preview-only
            # account. Supported scoped exports set this after enforcing source scope.
            if actor and not access.is_admin(actor) and response.get('Content-Disposition','').startswith('attachment') and not getattr(request,'document_export_checked',False):
                if getattr(response,'streaming',False):
                    response.close()
                return HttpResponseForbidden('原件下载或导出需要独立授权')
            if actor and response.status_code==403 and getattr(request,'resolver_match',None) and request.resolver_match.url_name in ('business_work_new','business_work','supplier_admission','supplier_admission_new','intake_pending','intake_master_batch','business_master_detail','supplier_history','supplier_history_amounts','supplier_history_detail'):
                access.audit(actor,'workflow_denied',route=request.resolver_match.url_name,method=request.method)
            if actor and response.status_code==200 and response.get('Content-Disposition','').startswith('attachment'):
                access.audit(actor,'export_response',route=request.path)
            return response
        finally:
            current_actor.reset(actor_token)
            current_action.reset(action_token)

    def process_view(self, request, view_func, view_args, kwargs):
        if not access.enabled():
            return None
        name=request.resolver_match.url_name
        public={'login','logout','change_password','stylesheet','app_js','quotation_js','fee_js','business_selection_js','human_review_js','file_review_js','operations_health'}
        if name in public:
            return None
        actor=access.fresh(request.user)
        if not actor:
            return redirect_to_login(request.get_full_path())
        admin=access.is_admin(actor)
        # Existing navigation URLs become the integrated secure views.
        if name in ('intake_upload','native_excel_upload'):
            from .document_views import uploads
            return uploads(request)
        if name=='integration_users' and request.GET.get('legacy')!='1':
            from .document_views import manage
            return manage(request)
        from django.conf import settings
        if name=='contract_search' and (not actor.is_superuser or getattr(settings, 'NAS_DEPLOYMENT', False)):
            from .document_views import library
            return library(request)
        if name=='home' and not admin:
            from .scoped_home import home
            return home(request)
        if name and name.startswith('document_'):
            if name=='document_download':
                request.document_export_checked=True
            return None
        # Even administrators use the same audit/check bridge for original streams.
        if name in ('source_preview','source_download'):
            from .source_preview_views import located
            from .document_views import preview,download
            _,path,sha,_,_=located(kwargs['kind'],kwargs['item_id'])
            occurrence=access.occurrence_for(path,sha)
            if occurrence is None:
                if admin:
                    return None
                raise PermissionDenied('原件尚无可授权文件身份')
            if name=='source_download':
                request.document_export_checked=True
                return download(request,occurrence.pk)
            return preview(request,occurrence.pk)
        if name in ('evidence','download','page_image','row_image'):
            from backend.core.models import Evidence
            from .document_views import preview,download
            proof=Evidence.objects.select_related('occurrence__asset').filter(pk=kwargs['evidence_id']).first()
            if not proof:
                raise PermissionDenied('资料不可用')
            if name=='download':
                request.document_export_checked=True
                return download(request,proof.occurrence_id)
            return preview(request,proof.occurrence_id)
        if name in ('machine_source_pdf','machine_controlled_source_pdf','machine_source_page'):
            from .document_views import preview
            occurrence=access.Policy(actor).occurrences('preview').filter(asset__sha256=kwargs['sha']).first()
            if not occurrence:
                raise PermissionDenied('资料不可用')
            return preview(request,occurrence.pk)
        if admin:
            return None
        if name in ('contract_folder_open','contract_unregistered_open'):
            raise PermissionDenied('普通账号不能打开服务器目录或未登记原件')
        if name=='contract_file_open':
            from .data_progress import ledger_rows
            row=next((r for r in ledger_rows(actor) if r['file_key']==kwargs['file_key']),None)
            occurrence=access.occurrence_for(row['path'],row['sha256']) if row else None
            if not occurrence:
                raise PermissionDenied('资料不可用')
            access.require(actor,'download',occurrence)
            access.audit(actor,'desktop_open',occurrence)
            return None
        if name=='unified_prices':
            if request.GET.get('export') and not access.Policy(actor).occurrences('export').exists():
                access.audit(actor,'denied',action='export',route=request.path)
                raise PermissionDenied('需要文件导出范围授权')
            request.document_export_checked=True
            return None
        if name in ('unified_price_relations','native_excel_price_detail','native_excel_partial_detail','excel_price_intake_detail','pdf_price_intake_detail'):
            from backend.ingestion.unified_prices import unified_queryset
            kind=kwargs.get('kind') or {'native_excel_price_detail':'NATIVE','native_excel_partial_detail':'PARTIAL','excel_price_intake_detail':'EXCEL','pdf_price_intake_detail':'PDF'}[name]
            if not unified_queryset({'kind':kind,'record':str(kwargs['item_id']),'include_pdf':'yes'},actor=actor).exists():
                raise PermissionDenied('资料不可用')
            if name=='unified_price_relations':
                return None  # The original relation view now scopes every endpoint.
            # The old relation page can expose associated records outside scope.
            from .document_views import preview
            if kind=='PDF':
                from backend.core.models import MachinePriceIntake
                occurrence=MachinePriceIntake.objects.get(pk=kwargs['item_id']).occurrence
            else:
                from .source_preview_views import located
                _,path,sha,_,_=located(kind,kwargs['item_id'])
                occurrence=access.occurrence_for(path,sha)
            if not occurrence:
                raise PermissionDenied('资料不可用')
            return preview(request,occurrence.pk)
        if name in ('native_excel_prices','native_excel_partial_prices','excel_price_intake','pdf_price_intake'):
            return redirect('workbench:unified_prices')
        if name=='native_excel_source_detail':
            from pathlib import Path
            from backend.core.models import NativeExcelSource
            from .document_views import preview,download
            source=NativeExcelSource.objects.filter(pk=kwargs['source_id']).first()
            occurrence=access.occurrence_for(Path(source.original_root)/source.relative_path,source.source_sha256) if source else None
            if not occurrence:
                raise PermissionDenied('资料不可用')
            if request.GET.get('download'):
                request.document_export_checked=True
                return download(request,occurrence.pk)
            return preview(request,occurrence.pk)
        if name and name.startswith('assistant'):
            # Every historical answer carries the permissions revision used to
            # create it. A changed rule invalidates that result, including streams.
            from backend.core.models import AssistantTurn
            revision=access.fingerprint(actor)
            turns=AssistantTurn.objects.filter(owner=actor)
            if kwargs.get('conversation'):
                turns=turns.filter(conversation=kwargs['conversation'])
            elif kwargs.get('turn_id'):
                turns=turns.filter(pk=kwargs['turn_id'])
            else:
                turns=turns.none()
            if any((t.progress or {}).get('document_rights')!=revision for t in turns):
                raise PermissionDenied('资料授权已变化；旧回答停止访问，请开始新的查询')
            if not access.Policy(actor).occurrences('ai').exists():
                raise PermissionDenied('需要AI读取资料范围授权')
            return None
        if name in ('quotations','quote_detail','quote_add','quote_manual_line','quote_reference_candidates','quote_options','quote_export','quote_history','quote_restore_line','quote_import_boq','quote_assist'):
            from backend.quotation.models import QuoteDraft
            from .document_quote import check_quote
            if name=='quote_export' and not access.Policy(actor).occurrences('export').exists():
                raise PermissionDenied('需要文件导出范围授权')
            if name=='quote_import_boq':
                if request.FILES:
                    raise PermissionDenied('资料先经授权上传与审核入库')
            if name=='quote_assist' and not access.Policy(actor).occurrences('ai').exists():
                raise PermissionDenied('批量价格建议需要AI读取资料范围授权')
            if kwargs.get('quote_id'):
                check_quote(actor,kwargs['quote_id'],'export' if name=='quote_export' else 'ai' if name=='quote_assist' else 'copy',include_history=name in ('quote_history','quote_restore_line'))
                request.document_export_checked=name=='quote_export'
            return None
        if name=='supplier_dashboard' or (name and name.startswith('supplier_cockpit')):
            # The cockpit scopes every number through backend.suppliers.cockpit.Scope (fully authorized files only).
            if not request.user.has_perm('suppliers.view_supplier'):
                raise PermissionDenied('需要既有供应商查询权限')
            return None
        if name in ('framework_agreements','framework_agreement_detail'):
            return None  # Both original views project package/file scope before rendering.
        if name=='framework_controls':
            from .document_business import require_contract
            require_contract(actor,kwargs['contract_id'])
            if request.FILES:raise PermissionDenied('附件先经资料上传审核')
            return None
        if name in ('supplier_history','supplier_history_amounts','supplier_history_detail'):
            if kwargs.get('pk'):
                from backend.suppliers.models import HistoricalContract
                from .pending_scope import historical_rows
                if not historical_rows(actor,HistoricalContract.objects.filter(pk=kwargs['pk'])).exists():raise PermissionDenied('历史合同不在处理范围')
            return None
        if name in ('intake_pending','intake_master_batch','intake_auto_confirm','business_master_index','business_master_detail','business_candidate_source','native_excel_quality'):
            if kwargs.get('candidate_id'):
                from backend.suppliers.models import BusinessMasterCandidate
                from .pending_scope import require_candidate
                candidate=BusinessMasterCandidate.objects.filter(pk=kwargs['candidate_id']).first()
                if not candidate:raise PermissionDenied('候选不可用')
                require_candidate(actor,candidate,'export' if request.GET.get('export') else 'copy')
            if name=='business_candidate_source':
                from .document_views import preview
                from .pending_scope import require_candidate
                require_candidate(actor,candidate)
                try:source=candidate.payload['sources'][kwargs['index']]
                except (IndexError,KeyError):raise PermissionDenied('资料不可用')
                occurrence=access.occurrence_for(source['path'],source['sha256'],actor,'preview')
                if not occurrence:raise PermissionDenied('资料不可用')
                return preview(request,occurrence.pk)
            return None
        if name in ('supplier_approval','supplier_approvals'):
            if kwargs.get('approval_id'):
                from backend.suppliers.models import SupplierApproval
                from .pending_scope import require_approval
                item=SupplierApproval.objects.filter(pk=kwargs['approval_id']).first()
                if not item:raise PermissionDenied('审批不可用')
                require_approval(actor,item)
            return None
        if name in ('supplier_admissions','supplier_admission_new','supplier_admission'):
            if request.FILES:raise PermissionDenied('申请附件先通过资料上传与独立审核')
            return None
        if name in ('supplier_record','supplier_record_action'):
            from .business_scope import require_supplier
            require_supplier(actor,kwargs['supplier_id'])
            access.audit(actor,'business_access',route=name,method=request.method,supplier_id=str(kwargs['supplier_id']))
            return None
        if name in ('supplier_contract_performance','supplier_evaluation','supplier_evaluation_new','supplier_evaluations','supplier_records','supplier_performance'):
            from .business_scope import require_ledger
            from backend.suppliers.models import SupplierEvaluation
            if name=='supplier_contract_performance':require_ledger(actor,kwargs['contract_id'])
            if name=='supplier_evaluation':
                contract=SupplierEvaluation.objects.filter(pk=kwargs['evaluation_id']).values_list('contract_id',flat=True).first()
                require_ledger(actor,contract)
            if request.FILES:raise PermissionDenied('附件须先经资料上传审核')
            access.audit(actor,'business_access',route=name,method=request.method)
            return None
        if name in ('supplier_dashboard_classic','supplier_contracts','supplier_detail','supplier_contract_detail','supplier_records','projects','supplier_performance'):
            from .document_business import supplier_read
            return supplier_read(request,supplier_id=kwargs.get('supplier_id'),contract_id=kwargs.get('contract_id'))
        if name in ('analysis_reference','analysis_report','analysis_report_ask','cost_analytics','cost_indicator_group'):
            if not access.Policy(actor).occurrences('ai').exists():
                raise PermissionDenied('需要AI读取资料授权')
            if request.GET.get('export') and kwargs.get('report_id'):
                from backend.core.models import CostAnalysisReport
                from .document_business import require_contract
                report=CostAnalysisReport.objects.filter(pk=kwargs['report_id'],owner=actor).first()
                if not report:
                    raise PermissionDenied('报告不存在')
                for row in report.payload.get('rows',[])+report.payload.get('estimate',{}).get('evidence',[]):
                    if row['kind']=='FORMAL':
                        from backend.core.models import PricePublication
                        pub=PricePublication.objects.filter(pk=row['item_id']).first()
                        if not pub:
                            raise PermissionDenied('资料不可用')
                        access.require(actor,'export',pub.price.primary_evidence.occurrence)
                    else:
                        from backend.ingestion.unified_prices import unified_queryset
                        if not unified_queryset({'kind':row['kind'],'record':row['item_id'],'include_pdf':'yes'},actor=actor,access_action='export').exists():
                            raise PermissionDenied('缺少报告引用资料导出授权')
                request.document_export_checked=True
            return None
        if name in ('business_contract','business_agreement_state','business_native_submission','business_rule_new','business_rule','business_work_new','business_repair_new','business_work','business_settlement','business_price_batch','framework_hub','framework_summary'):
            from .document_business import require_contract
            from backend.core.models import RuleVersion,WorkOrder,SettlementDraft,ContractPriceSubmission
            contract_id=kwargs.get('contract_id')
            for field,model,path in (('rule_id',RuleVersion,'contract_id'),('work_id',WorkOrder,'agreement_id'),('draft_id',SettlementDraft,'work_order__agreement_id'),('batch_id',ContractPriceSubmission,'contract_id')):
                if kwargs.get(field):
                    contract_id=model.objects.filter(pk=kwargs[field]).values_list(path,flat=True).first()
            if contract_id:
                require_contract(actor,contract_id,'export' if request.GET.get('export') else 'copy')
                if request.GET.get('export'):
                    request.document_export_checked=True
            elif name not in ('framework_hub','framework_summary'):
                raise PermissionDenied('业务对象不可用')
            if kwargs.get('source_id'):
                from backend.core.models import NativeExcelSource
                from pathlib import Path
                native=NativeExcelSource.objects.get(pk=kwargs['source_id'])
                occurrence=access.occurrence_for(Path(native.original_root)/native.relative_path,native.source_sha256)
                if not occurrence:
                    raise PermissionDenied('关联原件不可用')
                access.require(actor,'copy',occurrence)
            if request.FILES:
                raise PermissionDenied('文件先经资料上传与审核入库，再参与业务流程')
            return None
        if name=='help':
            return None
        # Legacy dashboards aggregate unscoped tables and stored analysis payloads.
        # Until an endpoint has a verified source-scoping adapter it stays closed
        # for scoped accounts, irrespective of old Django menu permissions.
        access.audit(actor,'legacy_denied',route=name or '')
        raise PermissionDenied('此业务入口尚未支持限定资料范围，请使用资料库或联系管理员')
