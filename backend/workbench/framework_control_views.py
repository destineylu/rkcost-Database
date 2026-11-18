import hashlib,json,uuid
from pathlib import Path
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.shortcuts import render,redirect,get_object_or_404
from django.core.exceptions import ValidationError,PermissionDenied
from django.contrib.auth import get_user_model
from backend.core.models import FrameworkControlProposal, Evidence, PricePublication, SourceGrant
from backend.settlement import controls
from .business_views import contract_queryset,EXPECTED,issue_text
from . import document_access as access


def proposal_visible(user,proposal):
    if not access.enabled() or access.is_admin(user):return True
    payload=proposal.payload
    if not isinstance(payload,dict):return False
    try:
        proof=Evidence.objects.select_related('occurrence__asset','occurrence__cluster').filter(pk=payload.get('evidence_id') or payload.get('parent_evidence_id')).first()
        if not proof or not access.allowed(user,'copy',proof.occurrence):return False
        old=payload.get('old_contract_id')
        if old and not contract_queryset(user).filter(pk=old).exists():return False
        ids=payload.get('publication_ids',[])
        if not isinstance(ids,list):return False
        publications=list(PricePublication.objects.filter(pk__in=ids).select_related('price__primary_evidence__occurrence__asset'))
        return len(publications)==len(set(ids)) and all(access.allowed(user,'copy',p.price.primary_evidence.occurrence) for p in publications)
    except (ValidationError,ValueError,TypeError):
        return False



def site_uploads(user):
    from backend.core.document_models import DocumentUpload
    from django.db.models import F
    return [u for u in DocumentUpload.objects.filter(status='approved',reviewed_at__isnull=False,reviewed_by__isnull=False,
        occurrence__isnull=False).exclude(owner_id=F('reviewed_by_id')).select_related('occurrence__asset','occurrence__cluster')
        if Path(u.filename).suffix.lower() in ('.pdf','.docx') and u.size_bytes<=15*1024*1024
        and u.sha256==u.occurrence.asset.sha256 and access.allowed(user,'search',u.occurrence) and access.allowed(user,'copy',u.occurrence)]

@login_required
@require_http_methods(['GET','POST'])
def index(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id);error=None;proof=None
    secure=access.enabled() and not access.is_admin(request.user)
    approved=site_uploads(request.user) if secure else []
    if request.method=='POST':
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请核对原始依据与适用范围')
            action=request.POST.get('action')
            if secure and action in ('version','allocation'):
                evidence=Evidence.objects.select_related('occurrence__asset','occurrence__cluster').filter(pk=request.POST.get('evidence_id')).first()
                if not evidence:raise PermissionDenied('计量依据不可用')
                access.require(request.user,'copy',evidence.occurrence)
                if action=='version':
                    if not contract_queryset(request.user).filter(pk=request.POST.get('old_contract_id')).exists():raise PermissionDenied('旧版合同不在授权范围')
                    ids=[x.strip() for x in request.POST.get('publication_ids','').split(',') if x.strip()]+request.POST.getlist('selected_publication_ids')
                    pubs=list(PricePublication.objects.filter(pk__in=ids).select_related('price__primary_evidence__occurrence__asset'))
                    if len(pubs)!=len(set(ids)):raise PermissionDenied('旧版单价不可用')
                    for pub in pubs:access.require(request.user,'copy',pub.price.primary_evidence.occurrence)
            if action=='version':
                ids=[x.strip() for x in request.POST.get('publication_ids','').split(',') if x.strip()]+request.POST.getlist('selected_publication_ids')
                controls.propose_window(request.user,contract,publication_ids=ids,**{k:request.POST.get(k,'') for k in ('old_contract_id','date_from','date_to','evidence_id','scope','reason')})
            elif action=='allocation':
                parts=[]
                for line in request.POST.get('parts','').splitlines():
                    if line.strip():
                        label,quantity=line.rsplit('|',1);parts.append({'label':label,'quantity':quantity.strip()})
                controls.propose_allocation(request.user,contract,evidence_id=request.POST.get('evidence_id'),parts=parts,scope=request.POST.get('scope',''),reason=request.POST.get('reason',''))
            elif action=='site':
                recipients=[int(x) for x in request.POST.get('grant_user_ids','').split(',') if x.strip()]
                if secure:
                    item=next((u for u in approved if str(u.pk)==request.POST.get('upload_id')),None)
                    if not item:raise PermissionDenied('请选择已审核并授权的计量附件')
                    from .document_views import source
                    path=source(item.occurrence);sha=item.sha256
                    for uid in recipients:
                        reviewer=get_user_model().objects.filter(pk=uid,is_active=True).first()
                        if not reviewer or not access.allowed(reviewer,'copy',item.occurrence):raise PermissionDenied('不能向未获该附件授权的人员扩展访问')
                        from .document_business import require_contract
                        require_contract(reviewer,contract.pk)
                else:
                    uploaded=request.FILES.get('file')
                    if not uploaded or uploaded.size>15*1024*1024 or Path(uploaded.name).suffix.lower() not in ('.pdf','.docx'):raise ValidationError('上传15MB以内真实PDF或Word计量/签证附件')
                    root=Path(settings.WORKBENCH_ROOT)/'site-measurement-uploads';root.mkdir(exist_ok=True)
                    raw=b''.join(uploaded.chunks());sha=hashlib.sha256(raw).hexdigest();path=root/(sha+Path(uploaded.name).suffix.lower())
                    if not path.exists():path.write_bytes(raw)
                    elif hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise ValidationError('原附件损坏，禁止覆盖')
                proof=controls.register_site(request.user,contract,path=path,sha256=sha,locator=json.loads(request.POST.get('locator','{}')),
                    quantity=request.POST.get('quantity'),unit=request.POST.get('unit'),name=request.POST.get('name'),reason=request.POST.get('reason',''),
                    grant_user_ids=recipients)
            elif action=='decide':
                proposal=get_object_or_404(FrameworkControlProposal,pk=request.POST.get('proposal_id'),contract=contract)
                if not proposal_visible(request.user,proposal):raise PermissionDenied('控制提案关联资料未授权')
                controls.decide(request.user,proposal,action=request.POST.get('outcome'),reason=request.POST.get('reason',''),token=request.POST.get('token'))
            else:raise ValidationError('控制操作无效')
            if not proof:return redirect(request.path)
        except EXPECTED as exc:error=issue_text(exc)
    proposals=[{'proposal':p,'decision':controls.head(p),'parts':[e for e in Evidence.objects.filter(raw_observation__allocation_id=str(p.pk)).select_related('occurrence__asset','occurrence__cluster') if not secure or access.allowed(request.user,'copy',e.occurrence)]} for p in FrameworkControlProposal.objects.filter(contract=contract).select_related('creator').order_by('-created_at') if proposal_visible(request.user,p)]
    grants=SourceGrant.objects.filter(user=request.user,revoked_at__isnull=True).values('occurrence_id')
    old_versions=contract_queryset(request.user).filter(cluster=contract.cluster,version__lt=contract.version)
    old_prices=PricePublication.objects.filter(price__line__contract__in=old_versions,price__primary_evidence__occurrence_id__in=grants,approved_scope__framework_settlement=True).select_related('price__line__contract').order_by('price__line__contract__version','price__name_raw')[:1000]
    return render(request,'workbench/business/framework_controls.html',{'contract':contract,'old_versions':old_versions,'old_prices':old_prices,'issue':error,'proof':proof,'proposals':proposals,'token':uuid.uuid4(),'nav':'framework','secure_site':secure,'approved_site_uploads':approved},status=400 if error else 200)
