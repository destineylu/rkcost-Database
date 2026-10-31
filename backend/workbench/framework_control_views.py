import hashlib,json,uuid
from pathlib import Path
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_http_methods
from django.shortcuts import render,redirect,get_object_or_404
from django.core.exceptions import ValidationError
from backend.core.models import FrameworkControlProposal, Evidence, PricePublication, SourceGrant
from backend.settlement import controls
from .business_views import contract_queryset,EXPECTED,issue_text

@login_required
@require_http_methods(['GET','POST'])
def index(request,contract_id):
    contract=get_object_or_404(contract_queryset(request.user),pk=contract_id);error=None;proof=None
    if request.method=='POST':
        try:
            if request.POST.get('checked')!='yes':raise ValidationError('请核对原始依据与适用范围')
            action=request.POST.get('action')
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
                uploaded=request.FILES.get('file')
                if not uploaded or uploaded.size>15*1024*1024 or Path(uploaded.name).suffix.lower() not in ('.pdf','.docx'):raise ValidationError('上传15MB以内真实PDF或Word计量/签证附件')
                root=Path(settings.WORKBENCH_ROOT)/'site-measurement-uploads';root.mkdir(exist_ok=True)
                raw=b''.join(uploaded.chunks());sha=hashlib.sha256(raw).hexdigest();path=root/(sha+Path(uploaded.name).suffix.lower())
                if not path.exists():path.write_bytes(raw)
                elif hashlib.sha256(path.read_bytes()).hexdigest()!=sha:raise ValidationError('原附件损坏，禁止覆盖')
                proof=controls.register_site(request.user,contract,path=path,sha256=sha,locator=json.loads(request.POST.get('locator','{}')),
                    quantity=request.POST.get('quantity'),unit=request.POST.get('unit'),name=request.POST.get('name'),reason=request.POST.get('reason',''),
                    grant_user_ids=[int(x) for x in request.POST.get('grant_user_ids','').split(',') if x.strip()])
            elif action=='decide':
                proposal=get_object_or_404(FrameworkControlProposal,pk=request.POST.get('proposal_id'),contract=contract)
                controls.decide(request.user,proposal,action=request.POST.get('outcome'),reason=request.POST.get('reason',''),token=request.POST.get('token'))
            else:raise ValidationError('控制操作无效')
            if not proof:return redirect(request.path)
        except EXPECTED as exc:error=issue_text(exc)
    proposals=[{'proposal':p,'decision':controls.head(p),'parts':Evidence.objects.filter(raw_observation__allocation_id=str(p.pk))} for p in FrameworkControlProposal.objects.filter(contract=contract).select_related('creator').order_by('-created_at')]
    grants=SourceGrant.objects.filter(user=request.user,revoked_at__isnull=True).values('occurrence_id')
    old_versions=contract_queryset(request.user).filter(cluster=contract.cluster,version__lt=contract.version)
    old_prices=PricePublication.objects.filter(price__line__contract__in=old_versions,price__primary_evidence__occurrence_id__in=grants,approved_scope__framework_settlement=True).select_related('price__line__contract').order_by('price__line__contract__version','price__name_raw')[:1000]
    return render(request,'workbench/business/framework_controls.html',{'contract':contract,'old_versions':old_versions,'old_prices':old_prices,'issue':error,'proof':proof,'proposals':proposals,'token':uuid.uuid4(),'nav':'framework'},status=400 if error else 200)
