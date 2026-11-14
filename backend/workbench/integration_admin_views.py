import json,re,uuid,sqlite3,tempfile
from pathlib import Path
from collections import Counter
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required,permission_required,user_passes_test
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.auth.forms import UserCreationForm as _UserCreationForm


class UserCreationForm(_UserCreationForm):
    """Account creation with Chinese labels, help text and messages for business administrators."""
    error_messages = {**_UserCreationForm.error_messages, 'password_mismatch': '两次输入的密码不一致。'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        username = self.fields['username']
        username.label = '登录名'
        username.help_text = '不超过150个字符，可用字母、数字及 @ . + - _'
        username.error_messages.update({'unique': '该登录名已存在。', 'required': '请填写登录名。'})
        self.fields['password1'].label = '密码'
        self.fields['password1'].help_text = '至少8位；不要与登录名相近，不要使用常见密码或纯数字。'
        self.fields['password2'].label = '确认密码'
        self.fields['password2'].help_text = '再次输入相同的密码。'
        for name in ('password1', 'password2'):
            self.fields[name].error_messages['required'] = '请填写密码。'
from django.core.exceptions import ValidationError,PermissionDenied,ObjectDoesNotExist
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count,Q
from django.http import Http404
from django.shortcuts import render,redirect
from django.views.decorators.http import require_GET,require_http_methods
from backend.core.models import (SystemConfiguration,AuditEvent,IntegrationReviewDecision,NativeExcelSource,
    NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,ExcelPriceIntake,PriceEvidenceRelation,PricePublication,
    ContractVersion,ContractPriceSubmission,WorkOrder,SettlementDraft,SourceGrant)
from backend.core.validation import canonical_digest
from .unified_price_views import pdf_scope


def require_admin(actor):
    from . import document_access
    if document_access.enabled():
        return document_access.require_admin(actor)
    if not actor.is_active or not actor.is_superuser:raise PermissionDenied('需要系统超级管理员权限')



def fee_rates(post):
    """Default quote estimate rates (percent); validated so a typo cannot reach every quote."""
    from decimal import Decimal,InvalidOperation
    from backend.quotation.services import FEE_DEFAULTS
    out={}
    labels={'quote_measures_rate':'措施费默认费率','quote_fees_rate':'规费默认费率','quote_vat_rate':'增值税默认税率'}
    for key,fallback in FEE_DEFAULTS.items():
        raw=(post.get(key) or fallback).strip()
        try:value=Decimal(raw)
        except InvalidOperation:raise ValueError(labels[key]+'请输入数字')
        if not value.is_finite() or not 0<=value<=100:raise ValueError(labels[key]+'应在0至100之间')
        out[key]=format(value.normalize(),'f')
    return out

@login_required
@require_http_methods(['GET','POST'])
def settings_page(request):
    require_admin(request.user);config=SystemConfiguration.objects.filter(key='workbench').first();issue=None;backup_result=None
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='backup':
                directory=Path(settings.WORKBENCH_ROOT)/'backups';directory.mkdir(exist_ok=True,parents=True)
                target=directory/('registry-'+uuid.uuid4().hex+'.sqlite3')
                source=sqlite3.connect(settings.DATABASES['default']['NAME']);destination=sqlite3.connect(target)
                try:source.backup(destination)
                finally:source.close();destination.close()
                source=sqlite3.connect(target)
                try:
                    with tempfile.TemporaryDirectory(prefix='registry-restore-') as temporary:
                        restored=sqlite3.connect(Path(temporary)/'restored.sqlite3')
                        try:source.backup(restored);assert restored.execute('pragma integrity_check').fetchone()[0]=='ok'
                        finally:restored.close()
                finally:source.close()
                backup_result=str(target)
                AuditEvent.objects.create(actor=request.user,operation='system.backup_restore_verified',entity_type='RegistryBackup',
                    entity_id=uuid.uuid4(),idempotency_key=uuid.uuid4(),payload={'path':str(target),'restore_verified':True})
            elif action=='save':
                count=int(request.POST.get('upload_batch_limit','30'));size=int(request.POST.get('upload_file_mb','40'))
                if not 1<=count<=30 or not 1<=size<=40:raise ValueError('上传参数超出安全上限：批次1至30，单文件1至40MB')
                from backend.assistant import model_settings
                models,active=model_settings.parse(request.POST)
                values={'upload_batch_limit':count,'upload_file_mb':size,'ai_models':models,'ai_active':active,
                    'quote_template_title':request.POST.get('quote_template_title','工程报价书').strip()[:100],
                    **fee_rates(request.POST),
                    'ai_inference_enabled':False,
                    'assistant_enabled':request.POST.get('assistant_enabled')=='yes',
                    'assistant_routing_enabled':request.POST.get('assistant_routing_enabled')=='yes',
                    'assistant_data_scope':request.POST.get('assistant_data_scope') if request.POST.get('assistant_data_scope') in ('full','desensitized') else 'full',
                    'assistant_max_steps':min(max(int(request.POST.get('assistant_max_steps') or 8),2),12),
                    'assistant_log_payloads':request.POST.get('assistant_log_payloads')=='yes'}
                with transaction.atomic():
                    config,created=SystemConfiguration.objects.get_or_create(key='workbench')
                    if int(request.POST.get('version','1'))!=config.version:raise ValueError('设置已变化，请重新打开')
                    before=dict(config.values);config.values=values;config.version+=1;config.save()
                    AuditEvent.objects.create(actor=request.user,operation='system.configure',entity_type='SystemConfiguration',
                        entity_id=config.pk,idempotency_key=uuid.uuid4(),payload={'before':before,'after':values,'version':config.version})
                messages.success(request,'设置已保存。')
            elif action=='test_model':
                from backend.assistant import config as model_config,model_settings
                model=next((m for m in model_config.current()['models'] if m['id']==request.POST.get('model')),None)
                if model is None:raise ValueError('请先保存该模型再测试')
                ok,text=model_settings.test(model)
                AuditEvent.objects.create(actor=request.user,operation='system.model_test',entity_type='SystemConfiguration',entity_id=config.pk if config else uuid.uuid4(),
                    idempotency_key=uuid.uuid4(),payload={'model':model['model'],'endpoint':model['endpoint'],'ok':ok})
                if ok:messages.success(request,text)
                else:messages.error(request,text,extra_tags='model')
                return redirect('workbench:integration_settings')
            else:raise ValueError('操作无效')
        except (ValueError,ValidationError,sqlite3.Error) as exc:issue=str(exc)
    from backend.assistant.config import current as assistant_settings
    from backend.assistant.routing import PURPOSES
    from backend.analysis.model_runtime import ENDPOINT as builtin_endpoint
    return render(request,'workbench/system_settings.html',{'config':config,'values':config.values if config else {},'assistant':assistant_settings(),'builtin_endpoint':builtin_endpoint,
        'issue':issue,'backup_result':backup_result,'model_purposes':PURPOSES,'nav':'system_settings','database':str(settings.DATABASES['default']['NAME'])},status=400 if issue else 200)


@login_required
@require_http_methods(['GET','POST'])
def users(request):
    require_admin(request.user);form=UserCreationForm(request.POST if request.method=='POST' and request.POST.get('action')=='create' else None);issue=None
    if request.method=='POST':
        try:
            action=request.POST.get('action')
            if action=='create':
                if form.is_valid():
                    with transaction.atomic():
                        actor=form.save()
                        AuditEvent.objects.create(actor=request.user,operation='system.user_create',entity_type='User',entity_id=uuid.uuid4(),
                            idempotency_key=uuid.uuid4(),payload={'user_id':actor.pk,'username':actor.username})
                    messages.success(request,'用户已创建；按需授予业务权限。');return redirect('workbench:integration_users')
            else:
                actor=get_user_model().objects.get(pk=request.POST.get('user_id'))
                with transaction.atomic():
                    if action=='supplier_scope':
                        from backend.suppliers.models import SupplierAccess,Supplier
                        if actor.is_superuser or actor.has_perm('core.view_machinepriceintake'):
                            raise ValueError('请先撤销全库查询角色；超级管理员不作为限定供应商身份')
                        supplier=Supplier.objects.get(pk=request.POST.get('supplier_id'))
                        SupplierAccess.objects.get_or_create(user=actor,supplier=supplier)
                        actor.user_permissions.add(Permission.objects.get(content_type__app_label='suppliers',codename='view_supplier'))
                    elif action in ('business_role','revoke_business_role'):
                        from .business_roles import ROLES
                        from backend.suppliers.services import supplier_scope
                        if supplier_scope(actor) is not None:raise ValueError('限定供应商身份不能授予内部审核或结算角色')
                        role=request.POST.get('business_role')
                        if role not in ROLES:raise ValueError('业务角色无效')
                        codes=ROLES[role][1]
                        permissions=[Permission.objects.get(content_type__app_label=code.split('.')[0],codename=code.split('.')[1]) for code in codes]
                        if action=='business_role':actor.user_permissions.add(*permissions)
                        else:actor.user_permissions.remove(*permissions)
                    elif action=='business_source_grant':
                        from backend.core.models import SourceOccurrence,SourceGrant,DocumentLinkRevision
                        from backend.suppliers.services import supplier_scope
                        source=SourceOccurrence.objects.get(pk=request.POST.get('business_source'),registry_namespace='business-phase-native-source-v1')
                        scope=supplier_scope(actor)
                        if scope is not None and not DocumentLinkRevision.objects.filter(occurrence=source,next_revision__isnull=True,state='confirmed',contract__supplier_contract__supplier_id__in=scope).exists():raise ValueError('该原件不属于所限供应商，不得扩大原件范围')
                        mode=request.POST.get('grant_mode')
                        if mode not in ('read','review','revoke'):raise ValueError('原件授权方式无效')
                        from django.utils import timezone
                        SourceGrant.objects.update_or_create(user=actor,occurrence=source,defaults={'can_review':mode=='review','revoked_at':timezone.now() if mode=='revoke' else None})
                    elif action=='quote_role':
                        if actor.supplier_scopes.exists():raise ValueError('限定供应商身份不可授予全库价格查询角色')
                        names=['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
                        actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=names))
                    elif action=='review_role':
                        actor.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='review_integration_evidence'))
                    elif action=='active':
                        if actor.pk==request.user.pk or actor.is_superuser:raise ValueError('本入口不停用当前用户或超级管理员')
                        actor.is_active=request.POST.get('active')=='yes';actor.save(update_fields=['is_active'])
                    else:raise ValueError('角色操作无效')
                    AuditEvent.objects.create(actor=request.user,operation='system.user_'+action,entity_type='User',entity_id=uuid.uuid4(),
                        idempotency_key=uuid.uuid4(),payload={'user_id':actor.pk,'username':actor.username,'action':action,
                            'supplier_id':request.POST.get('supplier_id',''),'business_role':request.POST.get('business_role',''),
                            'business_source':request.POST.get('business_source',''),'grant_mode':request.POST.get('grant_mode','')})
                messages.success(request,'用户授权操作已记录。')
        except (ValueError,ValidationError,ObjectDoesNotExist) as exc:issue=str(exc)
    from backend.suppliers.models import Supplier,SupplierAccess
    from .business_roles import ROLES
    from backend.core.models import SourceOccurrence
    return render(request,'workbench/system_users.html',{'form':form,'users':get_user_model().objects.all(),'suppliers':Supplier.objects.all(),
        'grants':SupplierAccess.objects.select_related('user','supplier'),'issue':issue,'nav':'system_settings','business_roles':[(key,value[0]) for key,value in ROLES.items()],
        'business_sources':SourceOccurrence.objects.filter(registry_namespace='business-phase-native-source-v1')})


@login_required
@require_GET
def audit(request):
    require_admin(request.user)
    page=Paginator(AuditEvent.objects.select_related('actor').order_by('-created_at'),50).get_page(request.GET.get('page'))
    from .audit_objects import object_name
    for event in page:event.object_name=object_name(event)
    return render(request,'workbench/system_audit.html',{'page':page,'nav':'system_settings'})


@login_required
@permission_required('core.view_nativeexcelpricecandidate',raise_exception=True)
@require_GET
def reviews(request):
    mode=request.GET.get('mode','batches')
    if mode in ('batches','exceptions'):
        from .business_views import contract_queryset
        from .review_queue import batch_queue,native_exceptions,technical_summary,reserved_native_ids
        from backend.suppliers.models import SupplierQuoteSource
        q=request.GET.get('q','').strip()[:120]
        contracts=contract_queryset(request.user).filter(authority_state='confirmed',applicability_confirmed=True)
        if q:contracts=contracts.filter(Q(name__icontains=q)|Q(business_number__icontains=q)|Q(supplier_contract__supplier__name__icontains=q)|Q(supplier_contract__project__name__icontains=q))
        if mode=='exceptions':
            from backend.pricing.contract_release import actor_for
            actor_for(request.user,'core.view_nativeexcelpricecandidate')
            source_id=request.GET.get('source','')
            if source_id:
                try:source_id=str(uuid.UUID(source_id))
                except ValueError:raise Http404
            records=native_exceptions(q,source_id)
            grouped={}
            for item in records:
                key=str(item['row'].source_id)
                group=grouped.setdefault(key,{'source':item['row'].source,'count':0,'kinds':Counter(),'target':item['target']})
                group['count']+=1
                for problem in item['issues']:group['kinds'][problem['kind']]+=1
            labels={'unit':'单位待核','precision':'计价精度待核','numeric':'数值待核','arithmetic':'金额差异'}
            for group in grouped.values():group['issue_text']='；'.join(labels.get(k,k)+str(v)+'处' for k,v in group['kinds'].items())
            return render(request,'workbench/review_contract_queue.html',{'nav':'review_center','mode':mode,'q':q,
                'exceptions':Paginator(records,40).get_page(request.GET.get('page')),'exception_count':len(records),
                'exception_groups':Paginator(list(grouped.values()),40).get_page(request.GET.get('page')),'source_filter':source_id,'exception_group_count':len(grouped)})
        queue=batch_queue(request.user,contracts,q);preparation=[]
        if request.user.has_perm('core.add_pricedraftrevision'):
            for contract in contracts.order_by('business_number','-version'):
                # Existing submission is resumed through its own immutable batch;
                # do not offer a second submission for those same source rows.
                links=SupplierQuoteSource.objects.filter(contract=contract.supplier_contract,confirmation_state='confirmed',excel_source_id__startswith='NATIVE:')
                for link in links:
                    source=NativeExcelSource.objects.filter(pk=link.excel_source_id[7:]).first()
                    if not source:continue
                    reserved=reserved_native_ids(contract,source)
                    grant=SourceGrant.objects.filter(user=request.user,can_review=True,revoked_at__isnull=True,occurrence__asset__sha256=source.source_sha256,
                        occurrence__original_path=str(Path(source.original_root)/source.relative_path)).exists()
                    if not grant:continue
                    from backend.pricing.contract_release import check_contract
                    try:check_contract(request.user,contract,source)
                    except (ValidationError,PermissionDenied):continue
                    summary=technical_summary(source.price_rows.exclude(pk__in=reserved).select_related('technical_resolution'))
                    if summary['clean']:preparation.append({'contract':contract,'source':source,'summary':summary})
        return render(request,'workbench/review_contract_queue.html',{'nav':'review_center','mode':mode,'q':q,
            'batches':Paginator(queue,30).get_page(request.GET.get('page')),'batch_count':len(queue),
            'preparation':preparation,'confirmed_count':contracts.count()})
    full=Counter(NativeExcelPriceCandidate.objects.exclude(technical_resolution__disposition='COST_ANALYSIS_NOT_BOQ').values_list('source_id',flat=True))
    partial=Counter(NativeExcelPartialPriceEvidence.objects.values_list('source_id',flat=True))
    legacy=Counter(ExcelPriceIntake.objects.values_list('source_sha256',flat=True))
    amount=Counter(NativeExcelPriceCandidate.objects.filter(amount_check='MONEY_MISMATCH_REVIEW').exclude(
        technical_resolution__disposition__in=['COST_ANALYSIS_NOT_BOQ','COLUMN_ALIGNED_ARITHMETIC']).values_list('source_id',flat=True))
    latest={}
    for r in IntegrationReviewDecision.objects.order_by('-created_at'):
        if r.target_key not in latest:latest[r.target_key]=r
    rows=[];missing=0
    q=request.GET.get('q','').strip()[:120];mode=request.GET.get('mode','all')
    for source in NativeExcelSource.objects.order_by('relative_path'):
        no_price=not(full[source.pk] or partial[source.pk] or legacy[source.source_sha256])
        missing+=no_price
        if q and q.casefold() not in (source.relative_path+' '+source.contract_codes_candidate+' '+source.project_group_candidate+' '+json.dumps(source.findings,ensure_ascii=False)).casefold():continue
        if mode=='missing' and not no_price:continue
        if mode=='amount' and not amount[source.pk]:continue
        rows.append({'source':source,'key':'NATIVE:'+str(source.pk),'full':full[source.pk],
            'partial':partial[source.pk],'amount':amount[source.pk],'missing':no_price,'latest':latest.get('NATIVE:'+str(source.pk))})
    allowed=pdf_scope(request)
    pdf=PriceEvidenceRelation.objects.filter(left_kind='PDF',relation='PDF_EXCEL_CONFLICT')
    if allowed is not None:pdf=pdf.filter(basis__pdf_sha256__in=allowed)
    pdf_groups=list(pdf.values('basis__pdf_sha256','basis__pdf_source_id').annotate(count=Count('id')).order_by('-count'))
    from .business_views import contract_queryset
    contracts=contract_queryset(request.user).filter(authority_state='confirmed',applicability_confirmed=True)
    if q:contracts=contracts.filter(Q(name__icontains=q)|Q(business_number__icontains=q)|Q(supplier_contract__supplier__name__icontains=q)|Q(supplier_contract__project__name__icontains=q))
    contracts=contracts.select_related('supplier_contract__project').order_by('business_number','-version')[:40]
    return render(request,'workbench/integration_reviews.html',{'contracts':contracts,**{'nav':'review_center','page':Paginator(rows,40).get_page(request.GET.get('page')),
        'missing_count':missing,'amount_count':sum(amount.values()),'pdf_count':pdf.count(),'pdf_groups':pdf_groups,'q':q,'mode':mode}})


@login_required
@permission_required('core.view_nativeexcelpricecandidate',raise_exception=True)
@require_http_methods(['GET','POST'])
def review_group(request,target):
    from .integration_review import review_snapshot,decide
    try:
        snap=review_snapshot(request.user,target,pdf_scope(request));issue=None
        if request.method=='POST':
            decide(request.user,target,request.POST.get('snapshot_hash'),request.POST.get('outcome'),request.POST.get('note',''),
                request.POST.get('request_key'),pdf_scope(request))
            messages.success(request,'技术审核记录已保存；未批准或发布任何价格。');return redirect('workbench:integration_review_group',target=target)
    except (ValueError,ValidationError,NativeExcelSource.DoesNotExist) as exc:
        if request.method=='GET':raise Http404
        issue=str(exc);snap=review_snapshot(request.user,target,pdf_scope(request))
    return render(request,'workbench/integration_review_group.html',{'nav':'review_center','snapshot':snap,'snapshot_hash':canonical_digest(snap),
        'request_key':uuid.uuid4(),'issue':issue,'events':IntegrationReviewDecision.objects.filter(target_key=target).select_related('actor').order_by('-created_at')},status=400 if issue else 200)


@login_required
@require_GET
def framework(request):
    return render(request,'workbench/framework_hub.html',{'nav':'framework',
        'agreements':ContractVersion.objects.filter(cluster__kind='framework'),
        'publications':PricePublication.objects.filter(price__line__contract__cluster__kind='framework').count(),
        'work_orders':WorkOrder.objects.count(),'settlements':SettlementDraft.objects.count()})


