"""Integrated document library, scoped administration, previews and quarantine review."""
import hashlib
import uuid
from pathlib import Path
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, Permission
from django.core import signing
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods
from backend.core.models import CaseCluster, SourceOccurrence
from backend.core.document_models import DocumentAccessRule, DocumentUpload, ACTIONS
from . import document_access as access
from .document_render import document_text, render_image
from .office_preview import OfficePending
from . import document_display as display

def source(occurrence):
    """Resolve only the server's registered source; every read checks its content hash."""
    uploaded = DocumentUpload.objects.filter(occurrence=occurrence, status='approved').first()
    if uploaded:
        path = Path(settings.WORKBENCH_ROOT) / 'document-quarantine' / uploaded.storage_key
    else:
        from backend.ingestion.source_paths import local_original
        path = local_original(occurrence.original_path)
    from .source_preview_views import verified
    return verified(path, occurrence.asset.sha256)

def fetch(user, occurrence_id, action):
    occurrence = get_object_or_404(SourceOccurrence.objects.select_related('asset','cluster'), pk=occurrence_id)
    access.require(user, action, occurrence)
    return occurrence

@login_required
@require_GET
def library(request):
    from .document_library import discover
    policy = access.Policy(request.user)
    context = discover(request, policy)
    scope = context.pop('content_scope')
    files = context.pop('files')
    can_export = bool(files) and all(policy.allows('export', o) and policy.allows('copy', o) for o in files)
    if request.GET.get('export') == 'xlsx':
        if not can_export:
            raise PermissionDenied('台账导出需要全部结果资料的复制与导出授权')
        from .contract_search_views import export_rows
        rows = [dict(o.library_status, display_path=display.location(o.original_path),
            sha256=o.asset.sha256, suffix=o.asset.extension) for o in files]
        request.document_export_checked = True
        access.audit(request.user, 'library_export', count=len(rows))
        return export_rows(rows)
    context['can_export'] = can_export
    page = Paginator(files, 40).get_page(request.GET.get('page'))
    content = content_hits(request.user, policy, context['q'], occurrences=scope) if context['q'] else None
    return render(request, 'workbench/documents/library.html', {**context, 'page':page, 'nav':'contract_search',
        'permission_admin':policy.admin, 'content':content})

def content_hits(user, policy, query, *, occurrences=None):
    """Passages inside authorized originals (backend/assistant/passages.py).

    Text results require both search and copy rights. A copy-only grant cannot
    reveal files that the user is not authorized to search; preview is separate.
    None when the index has not been built: the page is then the plain name search.
    """
    from backend.assistant import passages
    if not passages.index_path().exists():
        return None
    by_sha = {}
    for occurrence in occurrences if occurrences is not None else policy.occurrences('search'):
        if policy.allows('copy', occurrence):
            by_sha.setdefault(occurrence.asset.sha256, {})[occurrence.original_path] = occurrence
    allowed = {sha: tuple(copies) for sha, copies in by_sha.items()}
    hits, info = passages.search(query, allowed, limit=12)
    for hit in hits:
        occurrence = by_sha[hit['sha']][hit['path']]
        hit['occurrence'] = occurrence
        hit['file_name'] = display.filename(occurrence.original_path)
        hit['folder'] = display.folder(occurrence.original_path)
        hit['can_preview'] = policy.allows('preview', occurrence)
        # PDF passages carry their page; other formats open at the first page.
        is_pdf = Path(display.filename(occurrence.original_path)).suffix.lower() == '.pdf'
        hit['preview_page'] = hit['start'] if is_pdf and 1 <= hit['start'] <= 200 else 1
    access.audit(user, 'text_search', q=query, passages=len(hits))
    return {'hits': hits, 'matched': info['matched_passages']}

@login_required
@require_GET
def preview(request, occurrence_id):
    occurrence = fetch(request.user, occurrence_id, 'preview')
    token = signing.dumps({'user': request.user.pk, 'source': str(occurrence.pk), 'rights': access.fingerprint(request.user),
        'session': hashlib.sha256((request.session.session_key or '').encode()).hexdigest()}, salt='document-preview-v1', compress=True)
    try:
        page = int(request.GET.get('page', 1))
        # Validate the format before presenting a preview link.
        path = source(occurrence)
        image, total = render_image(path, page, request.user.username)
        image.close()
        from .office_preview import presentation
        preview_details = presentation(path,page)
    except OfficePending:
        response=render(request,'workbench/documents/preview_pending.html',{
            'filename':display.filename(occurrence.original_path),'page_number':page},status=202)
        response['Refresh']='5'
        response['Retry-After']='5'
        return response
    except (ValidationError, ValueError, OSError) as exc:
        return render(request, 'workbench/documents/unsupported.html', {'issue':str(exc), 'occurrence':occurrence}, status=422)
    can_copy = access.allowed(request.user, 'copy', occurrence)
    access.audit(request.user, 'preview', occurrence, page=page, confidential=not can_copy)
    return render(request, 'workbench/documents/preview.html', {'occurrence':occurrence,
        'filename':display.filename(occurrence.original_path), 'token':token, 'page_number':page, 'total':total,
        'previous':page-1 if page>1 else None, 'next':page+1 if page<total else None,
        'can_copy':can_copy, 'can_download':access.allowed(request.user,'download',occurrence), **preview_details})

@login_required
@require_GET
def image(request, occurrence_id):
    occurrence = fetch(request.user, occurrence_id, 'preview')
    try:
        data = signing.loads(request.GET.get('token',''), salt='document-preview-v1', max_age=180)
        if data != {'user':request.user.pk,'source':str(occurrence.pk),'rights':access.fingerprint(request.user),'session':hashlib.sha256((request.session.session_key or '').encode()).hexdigest()}:
            raise signing.BadSignature()
        page = int(request.GET.get('page',1))
        stamp = request.user.username + ' #' + str(request.user.pk) + ' · ' + timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')
        stream, total = render_image(source(occurrence), page, stamp)
    except signing.BadSignature:
        raise PermissionDenied('预览凭证已失效，请重新打开预览')
    except (ValidationError, ValueError, OSError):
        raise Http404('无法安全预览')
    access.audit(request.user, 'preview_image', occurrence, page=page)
    return FileResponse(stream, content_type='image/png')

@login_required
@require_GET
def text(request, occurrence_id):
    occurrence = fetch(request.user, occurrence_id, 'preview')
    access.require(request.user, 'copy', occurrence)
    try:
        content = document_text(source(occurrence))
    except (ValidationError, OSError, ValueError):
        raise Http404('此格式没有可复制文字')
    access.audit(request.user, 'copy', occurrence)
    return render(request, 'workbench/documents/text.html', {'filename':display.filename(occurrence.original_path), 'text':content})

@login_required
@require_GET
def download(request, occurrence_id):
    occurrence = fetch(request.user, occurrence_id, 'download')
    path = source(occurrence)
    access.audit(request.user, 'download', occurrence)
    return FileResponse(path.open('rb'), as_attachment=True, filename=display.filename(occurrence.original_path), content_type='application/octet-stream')

def is_technical_account(user):
    """Keep historical service, simulation and permission-fixture accounts out of HR pickers.

    This is a presentation classification, never a data deletion or access-control rule.
    """
    return user.username.casefold().startswith((
        'system-', '模拟-', 'perm_', 'integration-acceptance-', 'e2e-', 'demo-',
    ))


def safe_target(actor, target):
    if target.username.casefold() == 'rk' or target.pk == actor.pk:
        raise ValidationError('此入口不修改RK或当前登录管理员；保留既有权限')
    if target.is_superuser and not actor.is_superuser:
        raise PermissionDenied('不能修改超级管理员')

@login_required
@require_http_methods(['GET','POST'])
def manage(request):
    access.require_admin(request.user)
    from .integration_admin_views import UserCreationForm
    issue = None
    creation = UserCreationForm(request.POST if request.method=='POST' and request.POST.get('action')=='create' else None)
    if request.method == 'POST':
        try:
            with transaction.atomic():
                action = request.POST.get('action')
                if action == 'create':
                    if not creation.is_valid():
                        raise ValidationError('请核对创建用户表单')
                    from django.contrib.auth.password_validation import validate_password, UserAttributeSimilarityValidator, MinimumLengthValidator, CommonPasswordValidator, NumericPasswordValidator
                    validate_password(creation.cleaned_data['password1'],user=creation.instance,password_validators=[UserAttributeSimilarityValidator(),MinimumLengthValidator(8),CommonPasswordValidator(),NumericPasswordValidator()])
                    target = creation.save()
                    access.audit(request.user,'user_create',user_id=target.pk,username=target.username)
                elif action == 'edit':
                    target = get_user_model().objects.get(pk=request.POST.get('user_id'))
                    safe_target(request.user,target)
                    before = {'first_name':target.first_name,'email':target.email,'active':target.is_active}
                    target.first_name = request.POST.get('display_name','')[:150]
                    target.email = request.POST.get('email','')[:254]
                    target.is_active = request.POST.get('active')=='yes'
                    target.full_clean()
                    target.save(update_fields=['first_name','email','is_active'])
                    access.audit(request.user,'user_edit',user_id=target.pk,before=before,after={'first_name':target.first_name,'email':target.email,'active':target.is_active})
                elif action in ('role','role_remove'):
                    target = get_user_model().objects.get(pk=request.POST.get('user_id'))
                    safe_target(request.user,target)
                    role = request.POST.get('role')
                    if role not in access.TEMPLATES and role != 'system_admin':
                        raise ValidationError('角色无效')
                    if role == 'system_admin' and not request.user.is_superuser:
                        raise PermissionDenied('只有超级管理员可授予系统管理员角色')
                    name = access.ADMIN_GROUP if role=='system_admin' else '资料·'+access.TEMPLATES[role][0]
                    group, _ = Group.objects.get_or_create(name=name)
                    if role not in ('restricted','uploader'):
                        codes = ['view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']
                        group.permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
                    if action == 'role':
                        target.groups.add(group)
                    else:
                        target.groups.remove(group)
                    access.audit(request.user,action,user_id=target.pk,role=name)
                elif action == 'grant':
                    ids = request.POST.getlist('subjects')
                    group_id = request.POST.get('group_id','')
                    if (not ids and not group_id) or (ids and group_id) or len(ids)>100:
                        raise ValidationError('选择1至100个人员，或一个角色')
                    subjects = list(get_user_model().objects.filter(pk__in=ids)) if ids else []
                    for target in subjects:
                        safe_target(request.user,target)
                    if ids and len(subjects)!=len(set(ids)):
                        raise ValidationError('所选用户无效')
                    group = Group.objects.get(pk=group_id) if group_id else None
                    if group and (not group.name.startswith('资料·') or group.name==access.ADMIN_GROUP):
                        raise ValidationError('请选择资料角色')
                    actions = request.POST.getlist('actions')
                    template = request.POST.get('template')
                    if template in access.TEMPLATES:
                        actions = access.TEMPLATES[template][1]
                    if request.POST.get('effect') not in ('allow','deny'):
                        raise ValidationError('允许/禁止无效')
                    scope = request.POST.get('scope')
                    kwargs = {'cluster':None,'folder':'','occurrence':None}
                    if scope=='project':
                        kwargs['cluster'] = CaseCluster.objects.get(pk=request.POST.get('project_id'))
                    elif scope=='folder':
                        kwargs['folder'] = access.canonical_folder(request.POST.get('folder',''))
                    elif scope=='file':
                        kwargs['occurrence'] = SourceOccurrence.objects.get(pk=request.POST.get('occurrence_id'))
                    else:
                        raise ValidationError('请选择范围')
                    reason = request.POST.get('reason','').strip()
                    if not reason:
                        raise ValidationError('请填写授权理由')
                    for target in subjects or [None]:
                        rule = DocumentAccessRule.objects.create(user=target,group=group,actions=actions,effect=request.POST['effect'],reason=reason[:300],created_by=request.user,**kwargs)
                        access.audit(request.user,'rule_create',user_id=target.pk if target else None,group_id=group.pk if group else None,rule_id=str(rule.pk),actions=actions,effect=rule.effect,scope=scope,project_id=str(rule.cluster_id) if rule.cluster_id else None,folder=rule.folder,occurrence_id=str(rule.occurrence_id) if rule.occurrence_id else None,reason=reason)
                elif action=='revoke':
                    ids = request.POST.getlist('rules')
                    if not ids or len(ids)>200:
                        raise ValidationError('请选择1至200项授权')
                    rules = list(DocumentAccessRule.objects.filter(pk__in=ids,revoked_at__isnull=True).select_related('user'))
                    for rule in rules:
                        if rule.user:
                            safe_target(request.user,rule.user)
                        rule.revoked_at=timezone.now()
                        rule.save(update_fields=['revoked_at'])
                        access.audit(request.user,'rule_revoke',rule_id=str(rule.pk),actions=rule.actions,effect=rule.effect)
                else:
                    raise ValidationError('操作无效')
            messages.success(request,'已保存并记录审计；后续访问立即按新权限执行')
            return redirect('workbench:document_manage')
        except (ValidationError, ValueError, get_user_model().DoesNotExist, Group.DoesNotExist, CaseCluster.DoesNotExist, SourceOccurrence.DoesNotExist) as exc:
            issue = str(exc)
    query = request.GET.get('q','')[:150]
    sources = SourceOccurrence.objects.select_related('cluster','asset').order_by('original_path')
    if query:
        sources=sources.filter(original_path__icontains=query)
    page=Paginator(sources,40).get_page(request.GET.get('page'))
    effective_user=get_user_model().objects.filter(pk=request.GET.get('user')).first() if request.GET.get('user','').isdigit() else None
    policy=access.Policy(effective_user) if effective_user else None
    for occurrence in page:
        occurrence.display_name=display.filename(occurrence.original_path)
        occurrence.effective=[access.LABELS[a] for a in ACTIONS if policy.allows(a,occurrence)] if policy else []
    rules=DocumentAccessRule.objects.select_related('user','group','cluster','occurrence').filter(revoked_at__isnull=True).order_by('-created_at')
    if effective_user:
        from django.db.models import Q
        rules=rules.filter(Q(user=effective_user)|Q(group__user=effective_user)).distinct()
    rules=Paginator(rules,100).get_page(request.GET.get('rule_page'))
    for rule in rules:
        rule.action_labels=[access.LABELS[a] for a in rule.actions]
    role_choices=[(key,(value[0],[access.LABELS[a] for a in value[1]])) for key,value in access.TEMPLATES.items()]
    account_list = list(get_user_model().objects.all().order_by('username'))
    human_accounts = [u for u in account_list if not is_technical_account(u)]
    manageable = [u for u in human_accounts if u.pk != request.user.pk and u.username.casefold() != 'rk']
    technical_accounts = [u for u in account_list if is_technical_account(u)]
    return render(request,'workbench/documents/manage.html',{'form':creation,'issue':issue,'users':manageable,
        'inspection_users':human_accounts,'technical_users':technical_accounts,
        'roles':role_choices,'groups':Group.objects.filter(name__startswith='资料·').exclude(name=access.ADMIN_GROUP),
        'actions':access.LABELS.items(),'projects':CaseCluster.objects.all(),'rules':rules,'page':page,
        'effective_user':effective_user,'q':query,'nav':'system_settings'})

@login_required
@require_http_methods(['GET','POST'])
def uploads(request):
    from .document_uploads import stage, review
    issue=None
    policy=access.Policy(request.user)
    if request.method=='POST':
        try:
            if request.POST.get('action')=='review':
                review(request.user,request.POST.get('upload_id'),request.POST.get('decision')=='approve',request.POST.get('note',''))
            else:
                cluster=CaseCluster.objects.get(pk=request.POST['project_id']) if request.POST.get('project_id') else None
                upload=request.FILES.get('file')
                if upload is None:
                    raise ValidationError('请选择文件')
                stage(request.user,upload,request.POST.get('folder',''),cluster)
            messages.success(request,'已处理；资料入库不代表合同、金额或价格批准')
            return redirect('workbench:document_uploads')
        except (ValidationError,ValueError,OSError,CaseCluster.DoesNotExist,DocumentUpload.DoesNotExist) as exc:
            issue=str(exc)
    pending=[]
    for item in DocumentUpload.objects.select_related('owner','cluster').order_by('-created_at')[:500]:
        item.can_review=policy.allows('review_upload',folder=item.folder,cluster_id=item.cluster_id) and item.owner_id!=request.user.pk and item.status=='pending'
        if policy.admin or item.owner_id==request.user.pk or item.can_review:
            pending.append(item)
    folders=sorted({r.folder for r in policy.rules if r.effect=='allow' and 'upload' in r.actions and r.folder})
    projects=[c for c in CaseCluster.objects.all() if policy.allows('upload',cluster_id=c.pk)]
    from backend.ingestion.source_paths import SOURCE_HOME
    return render(request,'workbench/documents/uploads.html',{'items':pending,'folders':folders,'projects':projects,
        'default_folder':str(SOURCE_HOME),'admin':policy.admin,'issue':issue,'nav':'intake_upload'})
